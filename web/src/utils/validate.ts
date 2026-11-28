const NUMBER_RE = /^\+?\d{3,20}$/
const BODY_MAX = 500
const EXT_NUMBER_RE = /^\d{4,6}$/
const EXT_NAME_RE = /^[\p{L}\p{N}_.\- ]{1,40}$/u
const EXT_PASSWORD_RE = /^[A-Za-z0-9_!@#%+=.,:-]{12,80}$/

function isEmojiFree(text: string): boolean {
  for (const ch of text) {
    if (ch.codePointAt(0)! > 0xffff) return false
  }
  return true
}

function hasBadControl(text: string): boolean {
  for (const ch of text) {
    const cp = ch.codePointAt(0)!
    if (cp < 0x20 && cp !== 0x0a && cp !== 0x09) return true
    if (cp === 0x7f) return true
  }
  return false
}

export function validateSmsNumber(number: string): string | null {
  const s = (number || '').trim()
  if (!s) return '请输入接收号码'
  if (!NUMBER_RE.test(s)) return '号码格式不正确：可带 +，3–20 位数字，不含空格'
  return null
}

export function validateSmsBody(body: string): string | null {
  const s = body || ''
  const len = [...s].length
  if (len < 1) return '请输入短信内容'
  if (len > BODY_MAX) return `短信内容不能超过 ${BODY_MAX} 字`
  if (!isEmojiFree(s)) return '短信内容不能包含 emoji'
  if (hasBadControl(s)) return '短信内容包含非法控制字符'
  return null
}

export function validateExtension(input: { number?: string; name?: string; password?: string }): string | null {
  const number = (input.number || '').trim()
  if (!EXT_NUMBER_RE.test(number)) return '分机号须为 4–6 位数字'
  const name = (input.name || '').trim()
  if (!EXT_NAME_RE.test(name)) return '名称须为 1–40 个字符（字母、数字、中文、空格、点、横线、下划线）'
  const password = input.password || ''
  if (password && !EXT_PASSWORD_RE.test(password)) return '密码须为 12–80 个字符，仅限字母、数字及 _!@#%+=.,:-'
  return null
}
