// Vlastní hlas Piper (.onnx + .onnx.json) pro čtení nahlas v telefonu přes sherpa-onnx.
// sherpa-onnx potřebuje u modelu údaje (metadata) a seznam hlásek tokens.txt – stejně jako jeho skript
// scripts/piper/add_meta_data.py. Údaje se do souboru .onnx jen připíšou na konec (protobuf to dovoluje:
// opakované pole metadata_props č. 14 se slučuje), takže se 60 MB model nemusí celý přepisovat.

import { utf8Encode } from './bytes';

export interface PiperConfig {
  audio?: { sample_rate?: number };
  espeak?: { voice?: string };
  lang_code?: string;
  language?: { code?: string; name_english?: string; family?: string };
  num_speakers?: number;
  phoneme_id_map?: Record<string, number | number[]>;
  phoneme_type?: string;
}

/** Přečte .onnx.json a zkontroluje, že jde o hlas Piper, který telefon přečte. */
export function parsePiperConfig(text: string): PiperConfig {
  let c: PiperConfig;
  try {
    c = JSON.parse(text);
  } catch {
    throw new Error('Soubor .onnx.json je poškozený (není to JSON).');
  }
  if (!c || typeof c !== 'object' || !c.phoneme_id_map || !Object.keys(c.phoneme_id_map).length) throw new Error('Soubor .onnx.json není nastavení hlasu Piper (chybí phoneme_id_map).');
  if (c.phoneme_type && c.phoneme_type !== 'espeak') throw new Error(`Hlas používá „${c.phoneme_type}“ – telefon umí jen hlasy Piper s espeak (např. čeština, slovenština, angličtina).`);
  if (!c.audio?.sample_rate) throw new Error('V .onnx.json chybí vzorkovací frekvence (audio.sample_rate).');
  return c;
}

/** tokens.txt pro sherpa-onnx: „hláska id“ na řádek (jako add_meta_data.py). */
export function piperTokens(c: PiperConfig): string {
  return Object.entries(c.phoneme_id_map ?? {})
    .filter(([s]) => s !== '\n')
    .map(([s, i]) => `${s} ${Array.isArray(i) ? i[0] : i}\n`)
    .join('');
}

/** Metadata modelu pro sherpa-onnx (jako add_meta_data.py). */
export function piperMeta(c: PiperConfig): Record<string, string> {
  let rate = c.audio?.sample_rate ?? 22050;
  if (rate === 22500) rate = 22050;
  let voice = c.lang_code || c.espeak?.voice || 'cs';
  if (voice === 'pt-PT') voice = 'pt';
  return {
    model_type: 'vits',
    comment: 'piper',
    language: c.language?.name_english || voice,
    voice,
    version: '1',
    has_espeak: '1',
    has_g2pw: '0',
    n_speakers: String(c.num_speakers ?? 1),
    sample_rate: String(rate),
  };
}

function varint(n: number): number[] {
  const out: number[] = [];
  while (n > 0x7f) {
    out.push((n & 0x7f) | 0x80);
    n >>>= 7;
  }
  out.push(n);
  return out;
}

function field(no: number, data: Uint8Array): number[] {
  return [...varint((no << 3) | 2), ...varint(data.length), ...data];
}

/** Bajty, které se připíšou na konec .onnx: pro každý údaj ModelProto.metadata_props (14) = {key (1), value (2)}. */
export function onnxMetadataBytes(meta: Record<string, string>): Uint8Array {
  const out: number[] = [];
  for (const [k, v] of Object.entries(meta)) {
    const entry = [...field(1, utf8Encode(k)), ...field(2, utf8Encode(v))];
    out.push(...field(14, Uint8Array.from(entry)));
  }
  return Uint8Array.from(out);
}

export interface CloudVoice {
  name: string;
  onnx: { id: string; name: string; size?: string };
  json: { id: string; name: string };
}

/** Hlasy ve složce Překladač na Disku / Synology: páry „jméno.onnx“ + „jméno.onnx.json“. */
export function cloudVoices(files: { id: string; name: string; size?: string }[]): CloudVoice[] {
  const byName = new Map(files.map((f) => [f.name.toLowerCase(), f]));
  const out: CloudVoice[] = [];
  for (const f of files) {
    if (!/\.onnx$/i.test(f.name)) continue;
    const j = byName.get(`${f.name.toLowerCase()}.json`);
    if (j) out.push({ name: voiceName(f.name), onnx: f, json: j });
  }
  return out.sort((a, b) => a.name.localeCompare(b.name, 'cs'));
}

/** „cs_CZ-jirka-medium.onnx“ → „Jirka“, „muj-hlas.onnx“ → „Muj hlas“. */
export function voiceName(file: string): string {
  let s = file.replace(/\.onnx(\.json)?$/i, '');
  const m = /^[a-z]{2,3}_[A-Z]{2}-(.+?)(-(x_low|low|medium|high))?$/.exec(s);
  if (m) s = m[1];
  s = s.replace(/[_-]+/g, ' ').trim();
  return s ? s[0].toUpperCase() + s.slice(1) : 'Hlas';
}

/** Bezpečný název složky hlasu v telefonu. */
export function voiceSlug(name: string): string {
  return name.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'hlas';
}

/** Id vlastního hlasu v nastavení čtečky (ttsVoice). */
export const PIPER_PREFIX = 'piper:';
export const isPiperVoice = (id?: string) => !!id && id.startsWith(PIPER_PREFIX);

/** Text pro Piper po větách (krátké dohromady), stejné dělení jako u hlasu Androidu. */
export function splitSentences(text: string, max = 280): string[] {
  const parts: string[] = [];
  let cur = '';
  for (const sent of text.match(/[^.!?…]+[.!?…]*\s*/g) ?? [text]) {
    if ((cur + sent).length > max && cur) {
      parts.push(cur);
      cur = '';
    }
    cur += sent;
  }
  if (cur.trim()) parts.push(cur);
  return parts;
}
