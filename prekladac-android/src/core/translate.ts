// Překlad knihy: Google (zdarma), Claude, Gemini, DeepL, OpenAI-kompatibilní služby (OpenRouter, DeepSeek…).
import { normalizeUrl } from './inputs';
import Anthropic from '@anthropic-ai/sdk';
import type { Block, Book } from './book';

export const LANGUAGES: { code: string; name: string; english: string; deepl: string }[] = [
  { code: 'cs', name: 'čeština', english: 'Czech', deepl: 'CS' },
  { code: 'sk', name: 'slovenština', english: 'Slovak', deepl: 'SK' },
  { code: 'en', name: 'angličtina', english: 'English', deepl: 'EN-GB' },
  { code: 'de', name: 'němčina', english: 'German', deepl: 'DE' },
  { code: 'pl', name: 'polština', english: 'Polish', deepl: 'PL' },
  { code: 'fr', name: 'francouzština', english: 'French', deepl: 'FR' },
  { code: 'es', name: 'španělština', english: 'Spanish', deepl: 'ES' },
  { code: 'it', name: 'italština', english: 'Italian', deepl: 'IT' },
  { code: 'ru', name: 'ruština', english: 'Russian', deepl: 'RU' },
  { code: 'uk', name: 'ukrajinština', english: 'Ukrainian', deepl: 'UK' },
  { code: 'hu', name: 'maďarština', english: 'Hungarian', deepl: 'HU' },
];

export type EngineId = 'offline' | 'google' | 'google_cloud' | 'claude' | 'gemini' | 'deepl' | 'openai';

export interface EngineSettings {
  claudeKey?: string;
  claudeModel?: string;
  geminiKey?: string;
  geminiModel?: string;
  deeplKey?: string;
  googleCloudKey?: string;
  /** offline překlad: jazyky stahovat jen přes Wi-Fi (výchozí ano) */
  offlineWifiOnly?: boolean;
  openaiKey?: string;
  openaiBase?: string;
  openaiModel?: string;
}

export const ENGINES: { id: EngineId; name: string; hint: string; needs?: keyof EngineSettings }[] = [
  { id: 'offline', name: 'Offline v telefonu', hint: 'bez internetu a bez klíče (Google ML Kit); jazyk se stáhne jednou, asi 30 MB; běžná kvalita' },
  { id: 'google', name: 'Google (zdarma)', hint: 'bez klíče; u velkých knih pomaleji (Google omezuje počet požadavků)' },
  { id: 'google_cloud', name: 'Google Cloud', hint: 'oficiální, zdarma 500 000 znaků/měsíc, API klíč z Google Cloud', needs: 'googleCloudKey' },
  { id: 'claude', name: 'Claude', hint: 'nejlepší kvalita pro knihy, placené (API klíč)', needs: 'claudeKey' },
  { id: 'gemini', name: 'Google Gemini', hint: 'velmi dobrá kvalita, klíč má i bezplatnou úroveň', needs: 'geminiKey' },
  { id: 'deepl', name: 'DeepL', hint: 'DeepL Free/Pro, klíč z deepl.com', needs: 'deeplKey' },
  { id: 'openai', name: 'OpenRouter / OpenAI-kompatibilní', hint: 'DeepSeek, Mistral, Llama… (klíč + model)', needs: 'openaiKey' },
];

export const CLAUDE_MODELS = [
  { id: 'claude-opus-5-5', name: 'Claude Opus 5.5 (nejlepší kvalita)' },
  { id: 'claude-sonnet-5-5', name: 'Claude Sonnet 5.5 (levnější, rychlejší)' },
  { id: 'claude-haiku-5-5', name: 'Claude Haiku 5.5 (nejlevnější)' },
];
export const DEFAULT_CLAUDE_MODEL = 'claude-opus-5-5';
export const DEFAULT_GEMINI_MODEL = 'gemini-3.8-flash';

export interface Translator {
  maxChars: number;
  maxItems: number;
  translate(texts: string[], signal?: AbortSignal): Promise<string[]>;
}

type Fetch = typeof fetch;

/** Překlad přímo v telefonu (Google ML Kit) – nativní modul dodá aplikace přes setOfflineBackend(). */
export interface OfflineBackend {
  identifyLanguage(text: string): Promise<string>;
  translate(texts: string[], source: string, target: string, wifiOnly: boolean): Promise<string[]>;
}
let offlineBackend: OfflineBackend | null = null;
export function setOfflineBackend(b: OfflineBackend | null) {
  offlineBackend = b;
}

function langOf(code: string) {
  return LANGUAGES.find((l) => l.code === code) ?? LANGUAGES[0];
}

const SYSTEM = (lang: string) =>
  `You are a professional literary translator. Translate every string of the given JSON array into ${lang}. ` +
  'Keep the meaning, tone, style, dialogue punctuation and paragraph breaks; keep names unless they have an established translation. ' +
  'Do not add notes or explanations. Return exactly the same number of strings, in the same order.';

function decodeEntitiesSimple(t: string): string {
  return t.replace(/&#(\d+);/g, (_m, n) => String.fromCharCode(Number(n))).replace(/&quot;/g, '"').replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>').replace(/&amp;/g, '&');
}

function parseArray(raw: string): string[] {
  const s = raw.trim().replace(/^```(?:json)?\s*|\s*```$/g, '');
  const v = JSON.parse(s);
  const arr = Array.isArray(v) ? v : v.translations;
  if (!Array.isArray(arr)) throw new Error('Odpověď neobsahuje seznam překladů.');
  return arr.map((x: unknown) => String(x ?? ''));
}

async function httpJson(f: Fetch, url: string, init: RequestInit, service: string): Promise<any> {
  const res = await f(url, init);
  const text = await res.text();
  if (!res.ok) {
    let msg = text.slice(0, 300);
    try {
      const j = JSON.parse(text);
      msg = j.error?.message || j.message || msg;
    } catch {
      /* text */
    }
    if (res.status === 401 || res.status === 403) throw new Error(`${service}: neplatný nebo chybějící klíč (${res.status}). ${msg}`);
    if (res.status === 402) throw new Error(`${service}: došel kredit (402). ${msg}`);
    if (res.status === 429) throw new Error(`${service}: příliš mnoho požadavků nebo vyčerpaný limit (429). Zkuste to později.`);
    throw new Error(`${service}: chyba ${res.status}. ${msg}`);
  }
  return JSON.parse(text);
}

/** Přetížená nebo dočasně nedostupná služba (503, 500, 529, „overloaded“) – stojí za to zkusit jiný model. */
export function isOverloaded(e: unknown): boolean {
  const m = String((e as any)?.message ?? e);
  return /chyba (500|502|503|504|529)\b|overload|přetížen|unavailable|high demand/i.test(m);
}

/** Textové modely Gemini seřazené od nejlepšího pro překlad (jako ve Windows): vyšší generace, Pro > Flash > Lite,
 *  stabilní před náhledem, Gemma a modely s kódovým jménem na konec. */
export function rankGeminiModels(models: { name?: string; supportedGenerationMethods?: string[] }[]): string[] {
  const skip = /image|tts|audio|live|embedding|imagen|veo|aqa|learnlm|robotics|computer-use|lyria|nano-banana|transcribe|custom-?tools/;
  const rows: { id: string; score: number; late: number; preview: number }[] = [];
  for (const m of models) {
    const id = String(m.name ?? '').split('/').pop() ?? '';
    if (!/^(gemini|gemma)/.test(id) || skip.test(id) || !(m.supportedGenerationMethods ?? []).includes('generateContent')) continue;
    const ver = parseFloat(/-(\d+(?:\.\d+)?)(?:-|$)/.exec(id)?.[1] ?? '0');
    const tier = /-pro\b/.test(id) ? 0.5 : /-lite\b/.test(id) ? -0.5 : /-flash\b/.test(id) ? 0 : null;
    const gemma = id.startsWith('gemma');
    rows.push({ id, score: ver + (tier ?? 0), late: gemma ? 2 : tier === null ? 1 : 0, preview: /preview|exp/.test(id) ? 1 : 0 });
  }
  rows.sort((a, b) => a.late - b.late || b.score - a.score || a.preview - b.preview || a.id.localeCompare(b.id));
  return rows.map((r) => r.id);
}

/** 📋 Vybrat model… u Gemini (jako ve Windows): textové modely pro klíč s popisem, od nejlepšího pro překlad.
 *  Pro je zhruba o půl generace lepší než Flash, Flash-Lite o půl horší; aliasy „…-latest“ pod nejlepším svého typu,
 *  modely s kódovým jménem a Gemma na konec. */
export function geminiModelChoices(models: { name?: string; displayName?: string; supportedGenerationMethods?: string[] }[]): { id: string; label: string }[] {
  const skip = /image|tts|audio|live|embedding|imagen|veo|aqa|learnlm|robotics|computer-use|lyria|nano-banana|transcribe|custom-?tools/;
  const known = new Set(['pro', 'flash', 'lite', 'latest', 'preview', 'exp', 'experimental', 'it', '001', '002']);
  type Row = { id: string; name: string; ver: number; tier: 'pro' | 'flash' | 'lite' | ''; preview: boolean; latest: boolean; gemma: boolean; codename: boolean };
  const rows: Row[] = [];
  for (const m of models ?? []) {
    const id = String(m.name ?? '').split('/').pop() ?? '';
    if (!/^(gemini|gemma)/.test(id) || skip.test(id) || !(m.supportedGenerationMethods ?? []).includes('generateContent')) continue;
    const toks = id.split('-').slice(1);
    const ver = parseFloat(/-(\d+(?:\.\d+)?)(?:-|$)/.exec(id)?.[1] ?? '0');
    const words = toks.filter((t) => !/^[\d.]+$/.test(t) && !/^\d{2}-?\d{2}$/.test(t));
    const tier = words.includes('pro') ? 'pro' : words.includes('lite') ? 'lite' : words.includes('flash') ? 'flash' : '';
    const gemma = id.startsWith('gemma');
    rows.push({
      id, name: m.displayName || id, ver, tier, gemma,
      preview: words.some((w) => w === 'preview' || w === 'exp' || w === 'experimental'),
      latest: words.includes('latest'),
      codename: !gemma && (!tier || words.some((w) => w !== tier && !known.has(w))),
    });
  }
  const bonus: Record<string, number> = { pro: 0.5, flash: 0, lite: -0.5, '': 0 };
  const best: Record<string, number> = {};
  for (const r of rows) if (!(r.latest || r.codename || r.gemma)) best[r.tier] = Math.max(best[r.tier] ?? -9, r.ver + bonus[r.tier] - (r.preview ? 0.05 : 0));
  const kinds: Record<string, string> = {
    pro: 'Pro – nejlepší kvalita, pomalejší; bez fakturace často jen malý limit',
    flash: 'Flash – rychlý, dobrý překlad, bezplatná úroveň',
    lite: 'Flash-Lite – nejrychlejší a nejlevnější, slabší překlad',
    '': 'Gemini',
  };
  const out: { key: [number, number, number, string]; id: string; label: string }[] = [];
  for (const r of rows) {
    let group = 0, sc = 0, kind = '';
    if (r.gemma) {
      const size = /-(\d+)b(?:-|$)/.exec(r.id);
      group = 2; sc = r.ver * 1000 + (size ? Number(size[1]) : 0);
      kind = 'Gemma – otevřený model, zdarma, slabší než Gemini';
    } else if (r.codename) {
      group = 1; sc = r.ver;
      kind = 'experimentální model s kódovým jménem – Google jeho vlastnosti nezveřejnil, může zmizet';
    } else if (r.latest) {
      sc = (best[r.tier] ?? 0) - 0.001;
      kind = `${kinds[r.tier]} · vždy nejnovější (Google ho mění sám)`;
    } else {
      sc = r.ver + bonus[r.tier] - (r.preview ? 0.05 : 0);
      kind = kinds[r.tier] + (r.preview ? ' · náhled (preview), může se změnit' : '');
    }
    out.push({ key: [group, -sc, r.preview ? 1 : 0, r.id], id: r.id, label: `${r.name} – ${kind}` });
  }
  out.sort((a, b) => a.key[0] - b.key[0] || a.key[1] - b.key[1] || a.key[2] - b.key[2] || (a.key[3] < b.key[3] ? -1 : a.key[3] > b.key[3] ? 1 : 0));
  return out.map(({ id, label }) => ({ id, label }));
}

/** Modely Gemini, které smí zadaný klíč používat (pro 📋 Vybrat model…). */
export async function fetchGeminiModels(key: string, f: Fetch = fetch): Promise<{ id: string; label: string }[]> {
  if (!key.trim()) throw new Error('Nejdřív vložte API klíč (🌐 Získat klíč → aistudio.google.com → Create API key).');
  const j = await httpJson(f, 'https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000', { headers: { 'x-goog-api-key': key.trim() } }, 'Gemini');
  return geminiModelChoices(j.models ?? []);
}

/** Kolik jiných modelů Gemini zkusit, když je zvolený přetížený. */
export const GEMINI_OTHER_MODELS = 8;

export function makeTranslator(id: EngineId, target: string, s: EngineSettings, f: Fetch = fetch): Translator {
  const L = langOf(target);
  switch (id) {
    case 'offline': {
      const b = offlineBackend;
      if (!b) throw new Error('Offline překlad funguje jen v nainstalované aplikaci (APK), ne v Expo Go.');
      let source = '';
      return {
        maxChars: 3000,
        maxItems: 40,
        async translate(texts, signal) {
          if (signal?.aborted) throw new Error('Zastaveno.');
          if (!source) {
            // jazyk knihy se pozná z prvního úseku; „und“ = nepoznáno → zkusí se angličtina
            const found = await b.identifyLanguage(texts.join(' ').slice(0, 2000));
            source = found && found !== 'und' ? found.split('-')[0] : 'en';
          }
          if (source === L.code) return texts; // kniha už je v cílovém jazyce
          try {
            return await b.translate(texts, source, L.code, s.offlineWifiOnly !== false);
          } catch (e: any) {
            const m = String(e?.message ?? e);
            if (/nepodporuje/.test(m)) throw new Error(`Offline v telefonu: ${m} Zvolte jiný překladač.`);
            if (/wifi|Wi-Fi|network|download/i.test(m))
              throw new Error('Offline v telefonu: jazyk se ještě nestáhl. Připojte se k Wi-Fi (nebo v Nastavení povolte stahování přes mobilní data) a zkuste to znovu.');
            throw e;
          }
        },
      };
    }
    case 'google':
      return {
        maxChars: 4500,
        maxItems: 60,
        async translate(texts, signal) {
          const sep = '\n';
          const q = texts.map((t) => t.replace(/\s*\n\s*/g, ' ')).join(sep);
          const url = `https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=${L.code}&dt=t&q=${encodeURIComponent(q)}`;
          const j = await httpJson(f, url, { signal }, 'Google');
          await new Promise((ok) => setTimeout(ok, 1000)); // šetrně – Google pak méně často omezí přístup
          const out = (j[0] as any[]).map((x) => x[0]).join('');
          const parts = out.split(/\n/).map((p: string) => p.trim());
          if (parts.length === texts.length) return parts;
          if (texts.length === 1) return [out.trim()];
          // počet řádků nesedí – po jednom
          const res: string[] = [];
          for (const t of texts) res.push(...(await this.translate([t], signal)));
          return res;
        },
      };
    case 'google_cloud': {
      if (!s.googleCloudKey) throw new Error('Chybí API klíč pro Google Cloud Translation (Nastavení).');
      return {
        maxChars: 25000,
        maxItems: 100,
        async translate(texts, signal) {
          const j = await httpJson(f, `https://translation.googleapis.com/language/translate/v2?key=${encodeURIComponent(s.googleCloudKey!.trim())}`, {
            method: 'POST',
            signal,
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ q: texts, target: L.code, format: 'text' }),
          }, 'Google Cloud');
          const tr = (j.data?.translations ?? []) as any[];
          return tr.map((t) => decodeEntitiesSimple(String(t.translatedText ?? '')));
        },
      };
    }
    case 'claude': {
      if (!s.claudeKey) throw new Error('Chybí API klíč pro Claude (Nastavení).');
      const client = new Anthropic({ apiKey: s.claudeKey, dangerouslyAllowBrowser: true, maxRetries: 3 });
      return {
        maxChars: 12000,
        maxItems: 80,
        async translate(texts, signal) {
          const response = await client.beta.messages.create(
            {
              model: s.claudeModel || DEFAULT_CLAUDE_MODEL,
              max_tokens: 16000,
              betas: ['server-side-fallback-2026-07-01'],
              fallbacks: 'default',
              system: SYSTEM(L.english),
              output_config: {
                effort: 'medium',
                format: {
                  type: 'json_schema',
                  schema: {
                    type: 'object',
                    properties: { translations: { type: 'array', items: { type: 'string' } } },
                    required: ['translations'],
                    additionalProperties: false,
                  },
                },
              },
              messages: [{ role: 'user', content: JSON.stringify(texts) }],
            },
            { signal },
          );
          if (response.stop_reason === 'refusal') throw new Error('Claude tuto část odmítl přeložit.');
          if (response.stop_reason === 'max_tokens') throw new Error('Odpověď byla příliš dlouhá.');
          const text = response.content.map((b) => (b.type === 'text' ? b.text : '')).join('');
          return parseArray(text);
        },
      };
    }
    case 'gemini': {
      if (!s.geminiKey) throw new Error('Chybí API klíč pro Gemini (Nastavení).');
      let model = s.geminiModel || DEFAULT_GEMINI_MODEL;
      const ask = async (m: string, texts: string[], signal?: AbortSignal) => {
          const url = `https://generativelanguage.googleapis.com/v1beta/models/${m}:generateContent`;
          const j = await httpJson(f, url, {
            method: 'POST',
            signal,
            headers: { 'content-type': 'application/json', 'x-goog-api-key': s.geminiKey! },
            body: JSON.stringify({
              systemInstruction: { parts: [{ text: SYSTEM(L.english) }] },
              contents: [{ role: 'user', parts: [{ text: JSON.stringify(texts) }] }],
              generationConfig: { responseMimeType: 'application/json', responseSchema: { type: 'ARRAY', items: { type: 'STRING' } } },
            }),
          }, 'Gemini');
          const text = (j.candidates?.[0]?.content?.parts ?? []).map((p: any) => p.text ?? '').join('');
          if (!text) throw new Error('Gemini nevrátil žádný text (možná blokovaný obsah).');
          return parseArray(text);
      };
      return {
        maxChars: 12000,
        maxItems: 80,
        async translate(texts, signal) {
          try {
            return await ask(model, texts, signal);
          } catch (e) {
            if (!isOverloaded(e) || signal?.aborted) throw e;
            // zvolený model je přetížený – zkusí jiné dostupné modely (nejlepší první, Gemma nakonec)
            let others: string[] = [];
            try {
              const j = await httpJson(f, 'https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000',
                { signal, headers: { 'x-goog-api-key': s.geminiKey! } }, 'Gemini');
              others = rankGeminiModels(j.models ?? []).filter((m) => m !== model).slice(0, GEMINI_OTHER_MODELS);
            } catch {
              throw e;
            }
            let last: unknown = e;
            for (const m of others) {
              if (signal?.aborted) break;
              try {
                const out = await ask(m, texts, signal);
                model = m; // další části knihy už rovnou tímto modelem
                return out;
              } catch (e2) {
                last = e2;
                if (!isOverloaded(e2) && !/chyba 404|not found|not supported/i.test(String((e2 as any)?.message ?? e2))) throw e2;
              }
            }
            throw last;
          }
        },
      };
    }
    case 'deepl': {
      if (!s.deeplKey) throw new Error('Chybí API klíč pro DeepL (Nastavení).');
      const host = s.deeplKey.trim().endsWith(':fx') ? 'api-free.deepl.com' : 'api.deepl.com';
      return {
        maxChars: 25000,
        maxItems: 50,
        async translate(texts, signal) {
          const j = await httpJson(f, `https://${host}/v2/translate`, {
            method: 'POST',
            signal,
            headers: { 'content-type': 'application/json', authorization: `DeepL-Auth-Key ${s.deeplKey!.trim()}` },
            body: JSON.stringify({ text: texts, target_lang: L.deepl, preserve_formatting: true }),
          }, 'DeepL');
          return (j.translations as any[]).map((t) => t.text as string);
        },
      };
    }
    case 'openai': {
      if (!s.openaiKey) throw new Error('Chybí API klíč (Nastavení → OpenRouter / OpenAI-kompatibilní).');
      const base = (normalizeUrl(s.openaiBase ?? '') || 'https://openrouter.ai/api/v1').replace(/\/+$/, '');
      const model = s.openaiModel || 'deepseek/deepseek-chat';
      return {
        maxChars: 8000,
        maxItems: 60,
        async translate(texts, signal) {
          const j = await httpJson(f, `${base}/chat/completions`, {
            method: 'POST',
            signal,
            headers: { 'content-type': 'application/json', authorization: `Bearer ${s.openaiKey!.trim()}` },
            body: JSON.stringify({
              model,
              max_tokens: 8000,
              response_format: { type: 'json_object' },
              messages: [
                { role: 'system', content: `${SYSTEM(L.english)} Answer as JSON: {"translations": [...]}` },
                { role: 'user', content: JSON.stringify(texts) },
              ],
            }),
          }, 'OpenRouter');
          return parseArray(j.choices?.[0]?.message?.content ?? '');
        },
      };
    }
  }
}

// ------------------------------------------------------------ překlad celé knihy
export interface Progress {
  done: number;
  total: number;
  message: string;
}

type TextRef = { get: () => string; set: (v: string) => void };

export async function translateBook(
  book: Book,
  tr: Translator,
  target: string,
  onProgress: (p: Progress) => void,
  signal?: AbortSignal,
): Promise<Book> {
  const out: Book = { ...book, language: target, chapters: book.chapters.map((c) => ({ title: c.title, blocks: c.blocks.map((b) => ({ ...b }) as Block) })) };
  const refs: TextRef[] = [{ get: () => out.title, set: (v) => (out.title = v) }];
  for (const ch of out.chapters) {
    refs.push({ get: () => ch.title, set: (v) => (ch.title = v) });
    for (const b of ch.blocks) if (b.type === 'p' || b.type === 'h') refs.push({ get: () => b.text, set: (v) => (b.text = v) });
  }
  const total = refs.reduce((a, r) => a + r.get().length, 0);
  let done = 0;
  // dávky podle délky; příliš dlouhý odstavec se rozdělí na věty
  let batch: TextRef[] = [];
  let size = 0;
  const run = async (items: TextRef[]) => {
    if (signal?.aborted) throw new Error('Zastaveno.');
    const texts = items.map((r) => r.get());
    let res: string[] | null = null;
    for (let attempt = 0; attempt < 3 && !res; attempt++) {
      try {
        const r = await tr.translate(texts, signal);
        if (r.length === texts.length) res = r;
        else if (items.length > 1) {
          const half = Math.ceil(items.length / 2);
          await run(items.slice(0, half));
          await run(items.slice(half));
          return;
        }
      } catch (e: any) {
        if (signal?.aborted || attempt === 2 || /klíč|kredit|401|402|403/.test(String(e?.message))) throw e;
        // při omezení (429) se čeká déle – Google zdarma pak zase povolí přístup
        const limited = /429/.test(String(e?.message));
        if (limited) onProgress({ done, total, message: 'Služba dočasně omezila požadavky – čekám a pak pokračuji…' });
        await new Promise((ok) => setTimeout(ok, limited ? 60000 * (attempt + 1) : 1500 * (attempt + 1)));
      }
    }
    if (!res) throw new Error('Překlad se nepodařil.');
    items.forEach((r, i) => r.set(res![i] || r.get()));
    done += texts.reduce((a, t) => a + t.length, 0);
    onProgress({ done, total, message: `Přeloženo ${Math.round((done / Math.max(1, total)) * 100)} %` });
  };
  for (const r of refs) {
    const t = r.get();
    if (!t.trim()) continue;
    if (t.length > tr.maxChars) {
      if (batch.length) await run(batch);
      batch = [];
      size = 0;
      // dlouhý odstavec po větách
      const sentences = t.match(/[^.!?…]+[.!?…]+["“”»«]*\s*|[^.!?…]+$/g) ?? [t];
      const pieces: string[] = [];
      let cur = '';
      for (const sn of sentences) {
        if ((cur + sn).length > tr.maxChars && cur) {
          pieces.push(cur);
          cur = '';
        }
        cur += sn;
      }
      if (cur) pieces.push(cur);
      const parts = pieces.map((p) => ({ v: p }));
      await run(parts.map((p) => ({ get: () => p.v, set: (v: string) => (p.v = v) })));
      r.set(parts.map((p) => p.v.trim()).join(' '));
      continue;
    }
    if (size + t.length > tr.maxChars || batch.length >= tr.maxItems) {
      await run(batch);
      batch = [];
      size = 0;
    }
    batch.push(r);
    size += t.length;
  }
  if (batch.length) await run(batch);
  onProgress({ done: total, total, message: 'Hotovo' });
  return out;
}
