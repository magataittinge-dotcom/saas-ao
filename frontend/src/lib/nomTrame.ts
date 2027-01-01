// Le nom sous lequel une pièce s'enregistre. Celui de l'acheteur, tel que le serveur l'envoie (Content-Disposition, lisible en
// production où l'API est sur la même origine) : deux tableaux de prix d'un même dossier ne s'appellent plus tous les deux
// « DPGF.xlsx ». Sinon le nom de la pièce, avec l'extension du type reçu (Content-Type, toujours lisible) ; type inconnu :
// aucune extension inventée.

const EXTENSIONS: Record<string, string> = {
  'application/pdf': 'pdf',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
  'application/vnd.ms-excel': 'xls',
  'application/vnd.ms-excel.sheet.macroenabled.12': 'xlsm',
  'application/vnd.oasis.opendocument.spreadsheet': 'ods',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
  'application/msword': 'doc',
  'application/vnd.oasis.opendocument.text': 'odt',
  'application/rtf': 'rtf',
  'text/rtf': 'rtf',
  'text/csv': 'csv',
  'application/zip': 'zip',
}

function nomEnvoye(entete: string | undefined): string | null {
  const utf8 = entete?.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  if (utf8) { try { return decodeURIComponent(utf8) } catch { /* repli ci-dessous */ } }
  return entete?.match(/filename="?([^";]+)"?/i)?.[1] ?? null
}

export function nomTrame(piece: string, reponse: { entete?: string; mime?: string }): string {
  const envoye = nomEnvoye(reponse.entete)?.trim()
  if (envoye && /\.[a-z0-9]{1,5}$/i.test(envoye)) return envoye
  const extension = EXTENSIONS[(reponse.mime ?? '').split(';')[0].trim().toLowerCase()]
  return extension ? `${piece}.${extension}` : piece
}
