"""过滤「语义对齐」里的乱序映射：这是前段画面跨集乱跳的根源。

llm_align_script 让模型逐句点段号，模型会给出「第 1 句 → 第 10 集某段」这种乱序映射；
之前 make_shot 里有一条「语义已命中就跳过顺序检查」的旁路，于是前 9 秒之后直接跳到别的集。

做法：按句子顺序做一次单调过滤，落后于当前进度 5 秒以上的映射直接丢弃（回退到插值锚点）。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "过滤乱序映射" in text:
    print("已改过")
    raise SystemExit(0)

old = '''        except Exception as error:  # noqa: BLE001
            emit(phase="match", progress=71, message=f"语义对齐失败，回退字面匹配（{error}）")'''
new = '''        except Exception as error:  # noqa: BLE001
            emit(phase="match", progress=71, message=f"语义对齐失败，回退字面匹配（{error}）")
        # 过滤乱序映射：模型可能把第 1 句点到第 10 集，导致前段画面跨集乱跳
        if aligned_by_sentence:
            ordered_sentences = [int(cue.get("sentence", position))
                                 for position, cue in enumerate(cues)]
            seen: set[int] = set()
            frontier_abs = -1.0
            kept: dict[int, dict] = {}
            dropped = 0
            for sid in ordered_sentences:
                if sid in seen:
                    continue
                seen.add(sid)
                segment = aligned_by_sentence.get(sid)
                if segment is None:
                    continue
                starts = float(segment.get("abs_start") or 0.0)
                if starts + 5.0 < frontier_abs:
                    dropped += 1
                    continue
                kept[sid] = segment
                frontier_abs = max(frontier_abs, starts)
            aligned_by_sentence = kept
            if dropped:
                emit(phase="match", progress=71,
                     message=f"过滤乱序映射 {dropped} 句（画面按剧情顺序重新对齐）")'''
if old not in text:
    raise SystemExit("找不到语义对齐异常分支")
text = text.replace(old, new, 1)

P.write_text(text, encoding="utf-8")
print("已加：语义映射单调过滤")
