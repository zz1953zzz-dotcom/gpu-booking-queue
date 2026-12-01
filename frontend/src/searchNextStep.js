export function searchNextStep(availability) {
  if (!availability) return ''
  const { status, reasons } = availability
  if (status === 'CONFLICT' && reasons.some(reason => reason.code === 'RESERVATION_OVERLAP')) {
    return '存在预约重叠，请换卡或改时段。'
  }
  if (status === 'NEEDS_CONFIRMATION' && reasons.some(reason => reason.code === 'ESTIMATE_MISSING')) {
    return '预计结束时间未填写，请联系当前使用者确认。'
  }
  return ''
}
