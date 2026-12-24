"""Shared scene observations, whole-story synthesis and sentence-level source selection."""
import base64
import hashlib
import json
import math
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
from pathlib import Path


WRITING_RULE = ("先根据全片梗概构思完整的解说，再写可直接朗读的短句。每句只讲一个能由具体场景支持的事实。"
                "写明关键动作和结局揭示的原因。直接观察不到的身份、心理或动机只按对白归因。"
                "事实有限时可以缩短，禁止为凑字数编造情节、泛泛设问或添加互动口号。")


class VisionRefused(RuntimeError):
    """Provider explicitly declined these frames. Network errors use the normal retry path."""


def read_frame_text(batch, directory):
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    notes = {"ocrOnly": [scene["id"] for scene in batch]}
    for scene in batch:
        unique = []
        for i in range(3):
            rows, _ = engine(str(directory / f"{scene['id']}-{i}.jpg"))
            for _, text, confidence in rows or []:
                if confidence >= 0.8 and text.strip() and text not in unique:
                    unique.append(text)
        notes[scene["id"]] = "、".join(unique)
    return notes


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        temp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, indent=1)
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):
        return None


def sources(paths):
    result = []
    for path in map(Path, paths):
        info = path.stat()
        result.append([str(path.resolve()), info.st_size, info.st_mtime_ns])
    return result


def episode_number(path):
    stem = Path(str(path or "")).stem
    for pattern in (r"^(\d+)$", r"第\s*(\d+)\s*集", r"(?<![a-z])ep?\s*(\d+)(?!\d)", r"^(\d+)[_\-.\s]"):
        match = re.search(pattern, stem, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def source_episodes(paths):
    """Keep numeric episode names, assign remaining slots in import order."""
    numeric = [episode_number(path) for path in paths]
    reserved = set(numeric) - {None}
    seen = set()
    next_free = 1
    for number in numeric:
        if number is None or number in seen:
            while next_free in reserved or next_free in seen:
                next_free += 1
            number = next_free
        seen.add(number)
        yield number


def scene_windows(shots, duration, path, episode, offset):
    # Include short gaps left by scene detection, also bound the sampling interval of long takes.
    starts = sorted({0.0, duration, *(float(s["start"]) for s in shots if 0 < s["start"] < duration)})
    rows = []
    for left, right in zip(starts, starts[1:]):
        pieces = max(1, math.ceil((right - left) / 6))
        for i in range(pieces):
            a = round(left + i * (right - left) / pieces, 3)
            b = round(left + (i + 1) * (right - left) / pieces, 3)
            rows.append({"id": f"e{episode}s{len(rows)+1}", "episode": episode, "path": str(path),
                         "source": Path(path).name, "localStart": a, "localEnd": b,
                         "start": round(offset+a, 3), "end": round(offset+b, 3), "duration": round(b-a, 3)})
    return rows


def frame_content(scene, frame_dir, grab_frame):
    parts = []
    for i, fraction in enumerate((0.12, 0.50, 0.86)):
        start, end = scene["localStart"], scene["localEnd"]
        t = start + (end - start) * fraction
        path = frame_dir / f"{scene['id']}-{i}.jpg"
        if not path.exists() and not grab_frame(scene["path"], t, path):
            raise RuntimeError(f"抽帧失败：{scene['path']} @ {t:.2f}s")
        parts.append({"type": "text", "text": f"{scene['id']} {t:.2f}s"})
        parts.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii")}})
    return parts


def compact(scene):
    return {"id": scene["id"], "episode": scene["episode"], "start": scene["localStart"],
            "end": scene["localEnd"], "visual": scene["picture"], "dialogue": scene["dialogue"]}


def batches(items, budget):
    batch, size = [], 0
    for item in items:
        length = len(json.dumps(item, ensure_ascii=False))
        if batch and size + length > budget:
            yield batch
            batch, size = [], 0
        batch.append(item)
        size += length
    if batch:
        yield batch


def observe(shots, cues, out, use_vision, model, grab_frame, vision_json, progress):
    catalogue = []
    timed, loose = [], []
    for cue in cues:
        # Sparse ASR sometimes assigns a few words to minutes of silence. Keep the
        # words for story context, but don't present them as proof for each shot.
        units = len(re.findall(r"[A-Za-z0-9]+|[^\W_]", cue["text"]))
        (loose if cue["end"] - cue["start"] > max(12, 4 + units) else timed).append(cue)
    for shot in shots:
        row = dict(shot)
        row["dialogue"] = " ".join(c["text"] for c in timed
                                   if c["start"] < row["end"] and c["end"] > row["start"])
        row["looseDialogue"] = " ".join(c["text"] for c in loose if row["start"] <= c["start"] < row["end"])
        row["picture"] = ""
        catalogue.append(row)
    if not use_vision:
        return catalogue
    cache = out / "scene-cache"
    signature = digest(sources(dict.fromkeys(s["path"] for s in shots)))
    def observe_batch(batch):
        key = digest(["observe-v2", signature, model, [[s["id"], s["path"], s["localStart"], s["localEnd"]] for s in batch]])
        cache_file = cache / (key + ".json")
        notes = read(cache_file) or {}
        if not all(isinstance(notes.get(s["id"]), str) and (notes[s["id"]].strip() or s["id"] in notes.get("ocrOnly", [])) for s in batch):
            prompt = ('按镜头 ID 比较各自的三张连续帧，记录谁、物件、可见动作和前后变化。'
                      '抄录清晰可读的道具文字、字幕和人物称呼。标明转场、片名或片尾字幕。不要猜身份、关系和动机。返回 {"scenes":[{"id":"…","visual":"…"}]}。')
            parts = [{"type":"text", "text":prompt}]
            for scene in batch:
                parts.extend(frame_content(scene, cache / key, grab_frame))
            for attempt in range(2):
                try:
                    answer = vision_json(parts, model)
                    notes = {s["id"]: s["visual"] for s in answer.get("scenes", []) if isinstance(s, dict) and s.get("id") and isinstance(s.get("visual"), str)}
                    missing = [s["id"] for s in batch if not isinstance(notes.get(s["id"]), str) or not notes[s["id"]].strip()]
                    if missing:
                        raise ValueError("视觉分析缺少场景：" + ", ".join(missing))
                    break
                except VisionRefused:
                    notes = read_frame_text(batch, cache / key)
                    break
                except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                    if attempt:
                        raise
            save(cache_file, notes)
        for scene in batch:
            scene["picture"] = notes[scene["id"]]
            if scene["id"] in notes.get("ocrOnly", []):
                scene["observationMode"] = "ocr"
                if scene["picture"]:
                    scene["picture"] = "仅有画内文字（本地OCR，不能证明动作或地点）：" + scene["picture"]
        return len(batch)

    groups = [catalogue[i:i+3] for i in range(0, len(catalogue), 3)]
    if groups:
        completed = 0
        with ThreadPoolExecutor(max_workers=min(3, len(groups))) as pool:
            futures = [pool.submit(observe_batch, group) for group in groups]
            for future in as_completed(futures):
                completed += future.result()
                progress(100 * completed / len(shots), f"已分析 {completed}/{len(shots)} 个场景")
    return catalogue


def synopsis(scenes, chat, model):
    records = []
    for scene in sorted(scenes, key=lambda s:(s["episode"], s["localStart"])):
        row = compact(scene)
        if scene.get("looseDialogue"):
            row["时间不精确的长段转写，仅供背景"] = scene["looseDialogue"]
        records.append(row)
    if not records:
        raise ValueError("没有可分析的场景")
    while True:
        groups = list(batches(records, 14000))
        final = len(groups) == 1
        task = ("综合从第一集到最后一集的全部材料，写可供解说作者使用的完整剧情。"
                "按顺序写出人物身份和最初诉求、决定改变的原因、行动、揭晓的真实目的、最终选择及有证据的尾声。"
                "将线索连起来：对‘回来、回去、带给他们’等省略说法，追溯是谁从哪里出发、目前在哪里、东西从谁交给谁。"
                "若全剧情境唯一指向某处或某人，就写明并分别引用建立指代和作出决定的场景；仍有多种解释才标未明。"
                "分别核对出发、旅行转场、到达和决定离开的时序。较晚的对白可以回证先前已经发生的事；实拍地点、展签来源不等于剧中人物所在地。"
                "角色说自己准备去哪与画面已经抵达是两种事实。用连贯的剧情梳理代替逐镜头列举。"
                if final else "这只是连续的一部分。按发生顺序提取改变主线的事实、决定、物件用途、对白与未解线索。保留本段最后的重要信息，不能把分段边界当作全剧结局。")
        prompt = (task + "每个事实就近标原始场景 ID。优先保留清晰的画内字幕、信件和黑屏字卡的原意。"
                  "区分当事人、转述者、回忆、愿望和已发生的事。片名水印不能证明地点或身份。"
                  "语音识别可能串到相邻镜头，遇到矛盾以可读原片文字和动作交叉核对。最多 900 字。")

        def summarize(group):
            value = chat(prompt + "\n" + json.dumps(group, ensure_ascii=False), model=model, temperature=0.2).strip()
            if not value:
                raise ValueError("剧情分析返回空内容")
            return value

        if final:
            return summarize(groups[0])
        with ThreadPoolExecutor(max_workers=min(3, len(groups))) as pool:
            summaries = list(pool.map(summarize, groups))
        if len(summaries) >= len(records) and len(json.dumps(summaries, ensure_ascii=False)) >= len(json.dumps(records, ensure_ascii=False)):
            raise ValueError("剧情摘要超出上下文，无法完整合并")
        records = summaries


def likely_scenes(requests, story):
    def terms(text):
        words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower())
        return {term for word in words for term in
                ([word] if word.isascii() or len(word) == 1 else [word[i:i+2] for i in range(len(word)-1)])}

    scenes = story["scenes"]
    indexed = [terms(s["picture"] + " " + s["dialogue"]) for s in scenes]
    counts = Counter(term for tokens in indexed for term in tokens)
    ids = {s["id"] for s in plot_sources(story)}
    for _, line in requests:
        query = terms(line)
        scores = [sum(1 / counts[t] for t in query & tokens) for tokens in indexed]
        ids.update(scenes[i]["id"] for i in sorted(range(len(scenes)), key=scores.__getitem__, reverse=True)[:5] if scores[i])
    return [s for s in scenes if s["id"] in ids]


def sentence_map(lines, story, out, model, ask, *, previous=None, prioritize=True):
    """Search every scene for each line. A match must quote an actual observation or dialogue."""
    catalogue = [compact(s) for s in story["scenes"]]
    key = digest(["match-v8", model, story["sources"], story["plot"], catalogue])
    def cache_file(item):
        return out / "scene-cache" / (digest([key, item]) + ".json")
    # The preceding sentence can change who a pronoun refers to.
    requests = [(previous[i] if previous is not None else (lines[i - 1] if i else ""), line) for i, line in enumerate(lines)]
    resolved = {item: read(cache_file(item)) for item in dict.fromkeys(requests)}
    pending = [item for item, row in resolved.items() if row is None]
    if prioritize and len(catalogue) > 80 and pending:
        shortlist = likely_scenes(pending, story)
        if 0 < len(shortlist) < len(catalogue) / 2:
            # Search across all sources to rank candidates. Only promote verified
            # positive hits. Unresolved lines still get the exhaustive search.
            initial = sentence_map([line for _, line in pending], dict(story, scenes=shortlist), out, model, ask,
                                   previous=[prev for prev, _ in pending], prioritize=False)
            for item, row in zip(pending, initial):
                if row["path"]:
                    resolved[item] = row
                    save(cache_file(item), row)
            pending = [item for item in pending if resolved[item] is None]
    by_id = {s["id"]: s for s in story["scenes"]}
    for offset in range(0, len(pending), 16):
        subset = pending[offset:offset+16]
        candidates = {i: [] for i in range(1, len(subset)+1)}
        numbered = {i: item[1] for i, item in enumerate(subset, 1)}
        context = {i: item[0] for i, item in enumerate(subset, 1)}
        def search(group):
            prompt = ('按解说句逐句检索源场景。只选确实支持该句核心动作或事实的画面或对白；'
                      '描述物体移动、交换、拿取等动作需要 visual 清楚记录变化。静止的结果或事后承认不能给动作句配画。'
                      '转述说法、解释动机可以用 dialogue。每个事实都须有证据。允许倒叙，缺证据就省略。'
                      '画内台词或信件可证明说过、写过什么。片名角标、水印不能证明地点和身份。愿望不能证明行动已发生。'
                      '人物姓名、物件和“回去”的指代可由全剧已建立的事实确定；所选镜头必须呈现此句本身的决定、动作或原话。'
                      '每句在本批最多选两个最完整的证据，优先给与台词同步的动作或画内原文。'
                      '输出 {"matches":[{"line":1,"id":"场景ID","kind":"visual或dialogue",'
                      '"quote":"从所选字段复制一段连续的原文，不改标点，不用省略号"}]}。'
                      '\n全片剧情：' + story["plot"] + '\n解说：' + json.dumps(numbered, ensure_ascii=False)
                      + '\n各句的前一句（只用于消解指代）：' + json.dumps(context, ensure_ascii=False)
                      + '\n候选场景：' + json.dumps(group, ensure_ascii=False))
            answer = ask(prompt, model=model)
            allowed = {s["id"] for s in group}
            if not isinstance(answer.get("matches"), list):
                raise ValueError("逐句配画未返回 matches 列表")
            hits = []
            for hit in answer["matches"]:
                if not isinstance(hit, dict):
                    continue
                line, sid, kind = hit.get("line"), hit.get("id"), hit.get("kind")
                quote = str(hit.get("quote") or "").strip()
                if line not in candidates or sid not in allowed or kind not in ("visual", "dialogue") or not quote:
                    continue
                scene = by_id[sid]
                source = scene["picture" if kind == "visual" else "dialogue"]
                if quote in source:
                    hits.append((line, {"id":sid, "kind":kind, "quote":quote,
                                        "visual":scene["picture"], "dialogue":scene["dialogue"]}))
            return hits
        groups = list(batches(catalogue, 18000))
        with ThreadPoolExecutor(max_workers=min(3, len(groups)) or 1) as pool:
            for group_hits in pool.map(search, groups):
                for number, hit in group_hits:
                    candidates[number].append(hit)
        # Reject plausible but unsupported interpretations, even when only one scene was proposed.
        proposed = [{"line": i, "previous": context[i], "narration": numbered[i], "candidates": hits} for i, hits in candidates.items() if hits]
        accepted = {}
        def verify(group):
            verdict = ask("核对每句与所引证据。动作句要看得到实际变化，不能用事后对白或静态结果替代。"
                          "解释原因或转述对白可以匹配当时的对白。核对整句的主语、动词、地点和对象；"
                          "一个分句有证据不能替另一个分句过关。配角说的台词不能归给主角。语义相反、"
                          "人名地点仅见于水印、把愿望说成事实、错认说话者、配到不相干的同期画面、"
                          "含编造细节或仅主题相似就拒绝。一段转写可能跨多个镜头，优先选实际说话人、字卡或道具出现之处。"
                          '格式 {"accepted":[{"line":1,"id":"最合适的场景ID","kind":"原候选的kind"}]}。\n'
                          + "全剧仅用于核对称呼与方向，不能替代所选镜头的动作证据："
                          + story["plot"] + "\n" + json.dumps(group, ensure_ascii=False),
                          model=model)
            if not isinstance(verdict.get("accepted"), list):
                raise ValueError("证据核对未返回 accepted 列表")
            allowed = {p["line"] for p in group}
            return {item.get("line"): item for item in verdict["accepted"]
                    if isinstance(item, dict) and item.get("line") in allowed}
        if proposed:
            groups = list(batches(proposed, 12000))
            with ThreadPoolExecutor(max_workers=min(3, len(groups))) as pool:
                for decisions in pool.map(verify, groups):
                    accepted.update(decisions)
        for idx, line in numbered.items():
            options = candidates[idx]
            choice = accepted.get(idx, {})
            chosen = next((h for h in options if h["id"] == choice.get("id")
                           and (not choice.get("kind") or h["kind"] == choice["kind"])), None)
            scene = by_id[chosen["id"]] if chosen else {}
            row = {"text": line, "sceneId": scene.get("id", ""),
                   "path": scene.get("path", ""), "episode": scene.get("episode", 0),
                   "epName": scene.get("source", ""), "t": scene.get("localStart", 0),
                   "end": scene.get("localEnd", 0), "frameFrom": chosen["kind"] if chosen else "unmatched",
                   "cueText": chosen["quote"] if chosen else "", "chars": len(line), "seconds": round(len(line)/4.5, 2)}
            item = subset[idx-1]
            resolved[item] = row
            save(cache_file(item), row)
    unresolved = [item for item, row in resolved.items() if not row["path"] and not row.get("contextChecked")]
    if prioritize and unresolved and len({s["episode"] for s in story["scenes"]}) > 1:
        for group in batches(unresolved, 4500):
            links = resolve_references(group, story, model, ask)
            for i, item in enumerate(group, 1):
                row = resolved[item]
                row.update(links.get(i, {}), contextChecked=True)
                save(cache_file(item), row)
    return [dict(resolved[item], no=index) for index, item in enumerate(requests, 1)]


def plot_sources(story):
    ids = set(re.findall(r"\be\d+s\d+\b", story["plot"], re.IGNORECASE | re.ASCII))
    return [compact(s) for s in story.get("scenes", []) if s["id"] in ids]


def resolve_references(requests, story, model, ask):
    """A primary shot can show a decision whose destination was established earlier."""
    cited = plot_sources(story)
    if not cited:
        return {}
    by_id = {s["id"]: s for s in story["scenes"]}
    prompt = ("下列口播句缺少单个镜头能独立证明的证据。只有当缺的仅是人物身份、称呼、物件或来去方向的指代时，"
              "才选两处原片：primary 是配给观众的画面，必须发生本句的动作或说出这个决定；reference 仅解释指代。"
              "例如先前交代人物的来处，后来人物明确说要回去，合起来才知道决定回哪里。"
              "若缺的是第二个独立动作、反向动作或已抵达的证据，直接省略。禁止用两段动作拼成一条合格记录。"
              '返回 {"links":[{"line":1,"primary":{"id":"…","kind":"visual或dialogue","quote":"字段连续原文"},'
              '"reference":{"id":"…","kind":"visual或dialogue","quote":"另一字段连续原文"}}]}。'
              + "\n全片梗概：" + story["plot"] + "\n编号、前句与本句：" + json.dumps(dict(enumerate(requests, 1)), ensure_ascii=False)
              + "\n原片记录：" + json.dumps(cited, ensure_ascii=False))
    proposals = ask(prompt, model=model).get("links")
    if not isinstance(proposals, list):
        raise ValueError("指代核对未返回 links 列表")

    def quoted(part):
        if not isinstance(part, dict):
            return None
        scene, kind, quote = by_id.get(part.get("id")), part.get("kind"), part.get("quote")
        if scene and kind in ("visual", "dialogue") and isinstance(quote, str) and quote.strip():
            if quote in scene["picture" if kind == "visual" else "dialogue"]:
                return {"id": scene["id"], "kind": kind, "quote": quote,
                        "visual": scene["picture"], "dialogue": scene["dialogue"]}

    options = {}
    for proposal in proposals:
        if not isinstance(proposal, dict):
            continue
        i = proposal.get("line")
        if type(i) is not int or not 1 <= i <= len(requests):
            continue
        primary, reference = quoted(proposal.get("primary")), quoted(proposal.get("reference"))
        if primary and reference and primary["id"] != reference["id"]:
            options[i] = {"line": i, "text": requests[i-1][1], "primary": primary, "reference": reference}
    if not options:
        return {}
    verdict = ask("独立核对两段引文。primary 必须覆盖本句唯一的动作或选择，reference 只消解其中的身份或指代；"
                  "两个独立动作各落一处、证据相反、仅表愿望却说已成真，都必须拒绝。只返回合格行号。"
                  '格式 {"accepted":[1]}。\n' + json.dumps(list(options.values()), ensure_ascii=False), model=model).get("accepted")
    if not isinstance(verdict, list):
        raise ValueError("指代证据核对未返回 accepted 列表")
    matches = {}
    for i in verdict:
        if type(i) is not int or i not in options:
            continue
        primary, ref = options[i]["primary"], options[i]["reference"]
        scene = by_id[primary["id"]]
        matches[i] = {"sceneId": scene["id"], "path": scene["path"], "episode": scene["episode"],
                      "epName": scene["source"], "t": scene["localStart"], "end": scene["localEnd"],
                      "frameFrom": primary["kind"], "cueText": primary["quote"],
                      "referenceSceneId": ref["id"], "referenceQuote": ref["quote"]}
    return matches


def speech_attributions(lines, rows, scenes):
    """A reverse shot carrying the same subtitle does not establish a second speaker."""
    positions = {s["id"]: i for i, s in enumerate(scenes)}
    claims = []
    for number, (line, row) in enumerate(zip(lines, rows), 1):
        relay = re.search(r"转述|替.{1,16}传话", line)
        if not relay and not re.search(r"复述|重述|重复(?:了|着)?(?:这句|他的话|她的话)|称.{0,12}?(?:为|作)", line):
            continue
        i = positions.get(row.get("sceneId"))
        if i is not None:
            radius = 3 if relay else 1
            claims.append({"line": number, "text": line, "previous": lines[number-2] if number > 1 else "",
                           "selected": row["sceneId"], "context": [compact(s) for s in scenes[max(0, i-radius):i+radius+1]
                           if s["episode"] == scenes[i]["episode"]]})
    return claims


def story_arc_issues(lines, story, model, ask, matched_rows=None):
    prompt = ("独立审读整部剧的口播稿。只检查实质性缺失和矛盾：初次观看的人能否明白人物是谁、"
              "想得到什么、哪个事件改变决定、真正目的、结局的选择与后果。"
              "若主角身份参与了因果（例如职业让他识破或核实线索），全篇只称‘男子／有人’会丢失身份。"
              "若任务是受托传递，要让听众知道谁委托、谁执行、交给哪一方；可以用原片证实的群体称谓。"
              "原片明确交代的核心动机与结局不能只写半截。不要强加固定套路，支线或非必要的片尾不必补。"
              "让第一次听的人听懂方向：‘回去’是回哪，‘送信’是谁托谁送给谁。用前文已建立的关系解析省略的对象，仍无法唯一确定的不要猜。"
              "看后文如何回证先前的到达或决定，区分叙事发生地与拍摄地、展牌来源。"
              "确认人名和说话者；明确区别许愿、报道和已发生的行动。只列会使听众误解主线的缺失或错误，"
              "每项指出原片支持的具体修正；准确就返回空数组。不要写旁白，不必补进每件道具或片尾细节。"
              '返回 {"issues":["实际缺失或错误及有依据的修正"]}。'
              + "\n全剧梗概：" + story["plot"] + "\n梗概引用的原片记录：" + json.dumps(plot_sources(story), ensure_ascii=False)
              + "\n待审正文：" + json.dumps(lines, ensure_ascii=False))
    prompts = [prompt]
    attribution_prompt = None
    if matched_rows:
        scenes = {s["id"]: s for s in story.get("scenes", [])}
        shots = [{"line": i, "text": text, "shot": compact(scenes[row["sceneId"]]),
                  "reference": row.get("referenceQuote", "")}
                 for i, (text, row) in enumerate(zip(lines, matched_rows), 1) if row.get("sceneId") in scenes]
        if shots:
            listener = ask("你只听过以下旁白，不知道片名，也没有看过原片。请用自己的话复述："
                           "谁最初想做什么，什么改变了谁的决定，真实目的涉及哪几方，最终做了什么选择、去了哪里。"
                           "明确区分听清楚的事实与没交代的身份、关系和方向。禁止用常识补故事。"
                           '只返回 {"retelling":"听众能理解的内容","unclear":["听不出的重要信息"]}。\n口播：'
                           + json.dumps(lines, ensure_ascii=False), model=model)
            if not isinstance(listener.get("retelling"), str) or not isinstance(listener.get("unclear"), list):
                raise ValueError("听众复述未返回有效结果")
            prompts[0] += ("\n不知道原片的听众实际复述：" + json.dumps(listener, ensure_ascii=False)
                           + "\n将复述与全剧对照。若听众只听出一个例子，遗漏了整项任务的委托者、执行者和接收方，"
                             "或一直无法识别有明确身份的主角，指出句号与有依据的最小修正。"
                             "支线省略、原作留白不算缺失。不能把只出现在梗概中的事实算作口播已讲。")
        instruction = ("逐句复核即将渲染的镜头。若句子讲了两个先后发生的动作，该镜头却只呈现后一个，"
                       "就指出原句号和应拆开的两个动作。不要把‘从上一镜头切来’当作本镜头的动作。"
                       "读信和转述时要区分读者与原话作者，不能把信中人物的立场说成读信者自己的。"
                       "转述可由同期对白或字卡支持。reference 为已验证的前后文，只用于解释身份、关系及来去方向。只列实质错配，"
                       '返回 {"issues":["原句号及问题"]}。\n实际镜头：')
        groups = list(batches(shots, 14000))
        if len(groups) == 1:
            prompts[0] += "\n" + instruction + json.dumps(groups[0], ensure_ascii=False)
        else:
            prompts.extend(instruction + json.dumps(g, ensure_ascii=False) for g in groups)
        claims = speech_attributions(lines, matched_rows, story.get("scenes", []))
        if claims:
            attribution_prompt = ("只核实所声称的言语行为。把故事设定或审读者的概括写成某角色给出的称呼，"
                           "须指出问题并改为原片中的称呼。声称另一人复述时须有第二次独立发言的证据；"
                           "同一条第一人称对白跨正反打、字幕延续、听者近景或内心疑问均不能证明复述。"
                           "读信、转述、代传话时，查清哪一位先被点名、哪一句属于下一封信。器名、人名若自动转写"
                           "与清晰的原片画内字不同，采用画内字；无法确认专名就用有依据的身份称谓。"
                           "如上句已交代同一条原话，请直接删去无依据的复述句。"
                           '逐项检查相邻原片记录，只返回 {"issues":["句号和必要修正"]}。\n'
                           + json.dumps(claims, ensure_ascii=False))

    def audit(prompt):
        issues = ask(prompt, model=model).get("issues")
        if not isinstance(issues, list) or not all(isinstance(issue, str) for issue in issues):
            raise ValueError("全剧文案审读未返回有效问题清单")
        return issues

    if attribution_prompt:
        issues = audit(attribution_prompt)
        if issues:
            return issues
    if len(prompts) == 1:
        return audit(prompts[0])
    with ThreadPoolExecutor(max_workers=min(3, len(prompts))) as pool:
        return [issue for group in pool.map(audit, prompts) for issue in group]


def review_story_arc(lines, story, model, ask, target):
    issues = story_arc_issues(lines, story, model, ask)
    if not issues:
        return lines, issues
    rewrite = ("你是口播作者。把下面的原稿和纠错意见写成一篇可直接配音的全剧解说。"
               "听众第一次听就应能理解人物为何一起行动、事情为何发生、最终选择和原因。"
               "正文只说故事，不念质检结论、取证说明、字幕位置或片中未交代的支线。"
               "用剧中人已经建立的关系和地点说清收信送信、来去方向，可靠信息有限就用自然的简称。"
               "主角第一次出场就交代已知的称呼或身份。用因果把选择连起来，避免连续抄对白，不要重复同一个结局。"
               "每个数组元素只写一个短句，单句最多约 25 字，一处原片能承载它。避免用分号拼接。"
               f"维持原稿语种，整篇约 {target or sum(map(len, lines))} 字。"
               '只返回 {"lines":["口播句。"]}。'
               + "\n全剧梗概：" + story["plot"] + "\n原稿：" + json.dumps(lines, ensure_ascii=False)
               + "\n必须修正：" + json.dumps(issues, ensure_ascii=False))
    revised = ask(rewrite, model=model).get("lines")
    if not isinstance(revised, list) or not revised or not all(isinstance(v, str) and v.strip() for v in revised):
        raise ValueError("全剧文案审读未返回有效修订稿")
    return generated_sentences(revised), issues


def split_sentences(clean):
    clean = re.sub(r'(?<=[a-zA-Z])\.(?=\s|$)', ".\n", clean)
    return [piece.strip() for piece in re.findall(r'[^。！？!?\n]+(?:[。！？!?]+[”’」』"]*)?', clean)
            if re.search(r"\w", piece, re.UNICODE)]


def generated_sentences(parts):
    # Models sometimes put an entire paragraph in one JSON string. Match exactly
    # the units that the narrator will read and that the editor will render.
    return [sentence for part in parts for sentence in
            split_sentences(part.replace("；", "。").replace("; ", ". "))]


def unique_grounded_rows(lines, rows):
    """Keep separate facts in a shot, but do not narrate the same quotation twice."""
    seen = set()
    result = []
    for line, row in zip(lines, rows):
        if not row["path"]:
            continue
        clean = re.sub(r"[^\w]", "", line).casefold()
        scene = row.get("sceneId")
        keys = {(scene, "line", clean)}
        # Require an explicit speaker, a speech verb and a substantial verbatim
        # quote in the same source. Two different replies in one shot must survive.
        quote = re.match(r"^([他她]).*?(?:说|问|答)[，,：:“‘「『\s]*(.{7,})$", line)
        if scene and quote:
            words = re.sub(r"[^\w]", "", quote[2])
            source = re.sub(r"[^\w]", "", row.get("cueText", ""))
            if len(words) >= 7 and words in source:
                keys.add((scene, quote[1], words))
        if not keys.intersection(seen):
            result.append((line, row))
            seen.update(keys)
    return result


def prune_repeated_claims(grounded, out, model, ask):
    groups = {}
    for number, (line, row) in enumerate(grounded, 1):
        scene = row.get("sceneId")
        if scene:
            groups.setdefault(scene, []).append({"n": number, "text": line})
    recurring = {scene: group for scene, group in groups.items() if len(group) > 1}
    if not recurring:
        return grounded
    key = out / "scene-cache" / ("repetitions-" + digest([model, recurring]) + ".json") if out is not None else None
    answer = read(key) if key is not None else None
    if answer is None:
        answer = ask("同一镜头可含多个不同事实，也可能被重复解说。仅标出一个说法已经被同场另一句完整覆盖的行，"
                     "例如刚转述了来意又照念同一原话。优先保留交代主体和关系更清楚的一句。"
                     "问与答、不同人说相似的话、独有的情节或动机不能互相替代；不确定就保留。不得改写或补行。"
                     '返回 {"duplicates":[{"drop":2,"keep":1}]}，没有就返回空数组。\n'
                     + json.dumps(recurring, ensure_ascii=False), model=model)
        if isinstance(answer.get("duplicates"), list) and key is not None:
            save(key, answer)
    pairs = answer.get("duplicates")
    if not isinstance(pairs, list):
        raise ValueError("重复口播核对未返回有效列表")
    owners = {r["n"]: scene for scene, group in recurring.items() for r in group}
    remove, retained = set(), set()
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        a, b = pair.get("drop"), pair.get("keep")
        if type(a) is not int or type(b) is not int or a == b or a in retained or b in remove:
            continue
        if a in owners and owners[a] == owners.get(b):
            remove.add(a)
            retained.add(b)
    return [v for n, v in enumerate(grounded, 1) if n not in remove]


def revise_generated(lines, story, out, model, ask, style="", target=0):
    """Audit multi-episode AI narration as a story, then ground its individual lines."""
    multi = len({s["episode"] for s in story.get("scenes", [])}) > 1
    if multi:
        lines, _ = review_story_arc(lines, story, model, ask, target)
    revised = repair_generated(lines, story, out, model, ask, style, target)
    return finalize_story(revised, story, out, model, ask) if multi else revised


def finalize_story(lines, story, out, model, ask):
    """Check the actual renderable lines. Evidence repairs can erase an ending."""
    checkpoint = out / "scene-cache" / ("arc-" + digest(["arc-v6", model, story, lines]) + ".json") if out is not None else None
    cached = read(checkpoint) if checkpoint is not None else None
    if cached and isinstance(cached.get("lines"), list) and cached["lines"]:
        lines = cached["lines"]
        if cached.get("verified"):
            return lines
    rewrite_next = False
    for attempt in range(5):
        rows = sentence_map(lines, story, out, model, ask)
        grounded = unique_grounded_rows(lines, rows)
        if not grounded:
            require_matches(rows)
        grounded = prune_repeated_claims(grounded, out, model, ask)
        supported = [line for line, _ in grounded]
        issues = story_arc_issues(supported, story, model, ask, [row for _, row in grounded])
        if not issues:
            if supported != lines:
                # A deleted line may change the subject of the next sentence.
                require_matches(sentence_map(supported, story, out, model, ask))
            if checkpoint is not None:
                save(checkpoint, {"lines": supported, "verified": True})
            return supported
        if attempt == 4:
            raise ValueError("已能配画的文案仍未讲清全剧：" + "；".join(issues))
        if attempt == 2 or rewrite_next:
            rewrite_next = False
            brief = ("局部修订仍未讲清主线。根据完整剧情重新组织一版精简口播。围绕最初诉求、"
                     "改变决定的原因、真实目的与最终选择来写；删掉会让人误会的支线，不要罗列每句台词。"
                     "先把故事讲通顺，下一步会另行选镜。保留原语种；每句只陈述一个动作或决定。"
                     "只写角色发生了什么，不写审片评语，不用无答案的提问收尾。"
                     '返回 {"lines":["完整短句。"]}。\n全剧：' + story["plot"]
                     + "\n上一稿：" + json.dumps(supported, ensure_ascii=False) + "\n实质问题：" + json.dumps(issues, ensure_ascii=False))
            parts = ask(brief, model=model).get("lines")
            if not isinstance(parts, list) or not parts or not all(isinstance(p, str) and p.strip() for p in parts):
                raise ValueError("精简全剧稿未返回有效句子")
            lines = generated_sentences(parts)
            if checkpoint is not None:
                save(checkpoint, {"lines": lines, "verified": False})
            continue
        prompt = ("对已经逐句配画的口播做最小修改，解决审读指出的主线错误。"
                  "保留其他句子原文。把主体、发送者与接收者、最终选择或去向交代清楚；"
                  "原片已明确的结局不要再抛给观众猜。说清做了决定，不把决定说成已经到达。"
                  "每个新句只讲一件事，不能把查到线索、决定出发、实际到达拼在同一句。"
                  "不影响主线的枝节出现歧义时优先删减，不要为解释一句话再增加多个待证明的事实。"
                  "保持口播语种。不要念‘字幕、黑屏、画面未交代’等审读用语。"
                  "每处用原句号 line 定位，sentences 是取代这一句的完整短句数组；要补句可保留原句再加一句。"
                  "重复或会误导的提问可以删。只改有实质问题的行。"
                  '返回 {"edits":[{"line":1,"sentences":["改后的短句。"]}]}。'
                  + "\n全剧梗概：" + story["plot"] + "\n审读问题：" + json.dumps(issues, ensure_ascii=False)
                  + "\n已配画正文：" + json.dumps(dict(enumerate(supported, 1)), ensure_ascii=False))
        edits = ask(prompt, model=model).get("edits")
        replacements = {}
        for edit in edits if isinstance(edits, list) else []:
            if not isinstance(edit, dict):
                continue
            number, parts = edit.get("line"), edit.get("sentences")
            if (type(number) is int and 1 <= number <= len(supported) and isinstance(parts, list)
                    and all(isinstance(part, str) and part.strip() for part in parts)):
                replacements[number] = generated_sentences(parts)
        changed = [s for i, original in enumerate(supported, 1) for s in replacements.get(i, [original])]
        if not changed or changed == supported:
            # An empty local edit is not a corrected recap. Give the full-draft
            # rewrite a turn within the same bound before returning a failure.
            if attempt < 3:
                rewrite_next = True
                lines = supported
                continue
            raise ValueError("全剧审读没有修正缺失的主线：" + "；".join(issues))
        lines = changed
        if checkpoint is not None:
            save(checkpoint, {"lines": lines, "verified": False})


def condense_draft(lines, story, model, ask, style, target):
    total = sum(map(len, lines))
    result = []
    for start in range(0, len(lines), 16):
        group = lines[start:start+16]
        budget = max(1, round(target * sum(map(len, group)) / total))
        prompt = (WRITING_RULE + f" 本段约 {budget} 字，最多 {max(2, round(budget/15))} 句。"
                  "像向朋友讲一个故事，先交代起因，讲清改变局面的行动和后果。"
                  "同一动作的多种画面细节合并成一句。省略片名、字幕位置、镜头解读与无关的逐帧描述。"
                  "根据梗概校正本段解说稿。保持原稿语种，保留有据的事件和剧情顺序，"
                  "删除无依据的推断与重复句。保留本段承担的剧情作用，不要在中间段重复结局。每句一个事实，"
                  "对白转述须写明是谁说的，身份不明可写‘有人说’。"
                  '只输出 {"lines":["一句可配画的完整解说。"]}。'
                  + "\n风格：" + style + "\n全片梗概：" + story["plot"]
                  + "\n本段：" + json.dumps(group, ensure_ascii=False))
        revised = ask(prompt, model=model).get("lines")
        if not isinstance(revised, list) or not revised or not all(isinstance(v, str) and v.strip() for v in revised):
            raise ValueError("根据证据修订文案时模型没有返回有效的句子")
        result.extend(generated_sentences(revised))
    return result


def repair_generated(lines, story, out, model, ask, style, target):
    if target and sum(map(len, lines)) > target * 1.35:
        lines = condense_draft(lines, story, model, ask, style, target)
    checked = sentence_map(lines, story, out, model, ask)
    missing = [r for r in checked if not r["path"]]
    if not missing:
        return lines
    replacements = {}
    for group in batches([{"line": r["no"], "text": r["text"]} for r in missing], 5000):
        prompt = ("这些自动生成的解说句找不到一个能证明整句的场景。按原句号逐项修正："
                  "如果涉及多个时间或地点，把它拆成最多两句，每句只陈述一个场景中可以直接观察的事。"
                  "删掉跨场景比较、字幕格式、评价和推测，保留原意和原稿语种。只修这些句子，"
                  "每项保留至少一个有根据的事实。动作与事后解释分别成句。"
                  '返回 {"repairs":[{"line":1,"sentences":["第一句。","第二句。"]}]}。'
                  + "\n全片梗概：" + story["plot"] + "\n原片记录：" + json.dumps(plot_sources(story), ensure_ascii=False)
                  + "\n待修句：" + json.dumps(group, ensure_ascii=False))
        edits = ask(prompt, model=model).get("repairs")
        if not isinstance(edits, list):
            raise ValueError("自动稿拆句未返回 repairs 列表")
        allowed = {r["line"] for r in group}
        for item in edits:
            if not isinstance(item, dict) or item.get("line") not in allowed:
                continue
            parts = item.get("sentences")
            if isinstance(parts, list) and 1 <= len(parts) <= 2 and all(isinstance(p, str) and p.strip() for p in parts):
                replacements[item["line"]] = generated_sentences(parts)
    return [part for row in checked for part in replacements.get(row["no"], [row["text"]])]


def require_matches(rows):
    if not rows:
        raise ValueError("没有可配画的解说句")
    missing = [str(r["no"]) for r in rows if not r.get("path")]
    if missing:
        raise ValueError("以下解说句缺少原片证据，请改稿或指定镜头：" + "、".join(missing))
