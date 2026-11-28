const GSM_BASIC = new Set(
  ('@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"¤%&\'()*+,-./' +
    '0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿' +
    'abcdefghijklmnopqrstuvwxyzäöñüà').split('')
)
const GSM_EXT = new Set(['^', '{', '}', '\\', '[', '~', ']', '|', '€'])

function gsmSeptets(text: string): number | null {
  let total = 0
  for (const ch of text) {
    if (GSM_BASIC.has(ch)) total += 1
    else if (GSM_EXT.has(ch)) total += 2
    else return null
  }
  return total
}

function smsParts(units: number, single: number, multi: number): number {
  if (units <= 0) return 0
  if (units <= single) return 1
  return Math.ceil(units / multi)
}

export function estimateSms(text: string): { chars: number; min: number; max: number } {
  const chars = [...text].length
  if (!chars) return { chars: 0, min: 0, max: 0 }
  const ucs2Units = text.length // UTF-16 code units
  const ucs2Parts = smsParts(ucs2Units, 70, 67)
  const septets = gsmSeptets(text)
  if (septets === null) return { chars, min: ucs2Parts, max: ucs2Parts }
  const gsmParts = smsParts(septets, 160, 153)
  return { chars, min: gsmParts, max: ucs2Parts }
}
