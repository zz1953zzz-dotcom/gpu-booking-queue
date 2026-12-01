import assert from 'node:assert/strict'
import { searchNextStep } from '../src/searchNextStep.js'

const reservation = '存在预约重叠，请换卡或改时段。'
const estimate = '预计结束时间未填写，请联系当前使用者确认。'
const cases = [
  ['预约', 'CONFLICT', ['RESERVATION_OVERLAP'], reservation],
  ['缺少预计结束', 'NEEDS_CONFIRMATION', ['ESTIMATE_MISSING'], estimate],
  ['不可用优先', 'UNAVAILABLE', ['FAULT','RESERVATION_OVERLAP','ESTIMATE_MISSING'], ''],
  ['预约优先', 'CONFLICT', ['ESTIMATE_MISSING','RESERVATION_OVERLAP'], reservation],
  ['仅维护', 'CONFLICT', ['MAINTENANCE'], ''],
  ['无冲突', 'NO_KNOWN_CONFLICT', [], ''],
  ['其他待确认', 'NEEDS_CONFIRMATION', ['ESTIMATE_AFTER_START'], '']
]
for (const [name,status,codes,expected] of cases) {
  assert.equal(searchNextStep({status, reasons: codes.map(code => ({code}))}),expected,name)
  console.log('PASS', name)
}
assert.equal(searchNextStep(null), '')
console.log('PASS 缺资料')
