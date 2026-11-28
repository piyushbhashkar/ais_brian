// SMS segment math. Any character outside GSM 03.38 (Thai included) forces UCS-2: 70 chars single, 67 per part.
const GSM = "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà";
const GSM_EXT = "^{}\\[~]|€";

export function smsSegments(text) {
  const s = String(text ?? "");
  let gsmLen = 0;
  let ucs2 = false;
  for (const ch of s) {
    if (GSM.includes(ch)) gsmLen += 1;
    else if (GSM_EXT.includes(ch)) gsmLen += 2;
    else {
      ucs2 = true;
      break;
    }
  }
  if (ucs2) {
    const units = s.length;
    return { encoding: "UCS-2", chars: units, parts: units <= 70 ? 1 : Math.ceil(units / 67), limit: units <= 70 ? 70 : 67 };
  }
  return { encoding: "GSM-7", chars: gsmLen, parts: gsmLen <= 160 ? 1 : Math.ceil(gsmLen / 153), limit: gsmLen <= 160 ? 160 : 153 };
}
