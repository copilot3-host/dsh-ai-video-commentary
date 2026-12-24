import { resolvePickerStart, dirOf, nearestExistingDir, psQuote } from '../lib/picker.js'

const SRC = (process.env.USERPROFILE || process.env.HOME || '.') + '\\Desktop\\短剧解说\\原片'
const cases = [
  ['fallback only', resolvePickerStart({ fallback: SRC })],
  ['initial = drama folder', resolvePickerStart({ initial: SRC + '\\前夫高攀不起：许总她独自美丽 卡点11' })],
  ['initial missing -> fallback', resolvePickerStart({ initial: SRC + '\\不存在的剧', fallback: SRC })],
  ['initial file asFile', resolvePickerStart({ initial: SRC + '\\a.mp4', asFile: true })],
  ['dirOf file', dirOf('C:\\Users\\Example\\Desktop\\短剧解说\\片尾.mp4')],
  ['nearest of bogus', nearestExistingDir('C:\\不存在\\x\\y')],
  ['quote escape', psQuote("O'Brien")],
  ['empty', resolvePickerStart({})],
  ['defaultDir wins over fallback', resolvePickerStart({ defaultDir: 'C:\\Users', fallback: SRC })]
]
for (const [label, value] of cases) console.log(label.padEnd(32), '=>', JSON.stringify(value))
