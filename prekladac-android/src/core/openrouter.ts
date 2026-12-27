// 🔑 Přihlášení k OpenRouteru (OAuth PKCE) a modely zdarma – stejně jako ve Windows (prekladac/openrouter_auth.py).
// Prohlížeč otevře openrouter.ai/auth, uživatel se přihlásí a povolí přístup, OpenRouter vrátí aplikaci kód
// (prekladac://openrouter?code=…) a ten se vymění za API klíč. Heslo aplikace nevidí, klíč se uloží šifrovaně.

import { sha256 } from './crypto';
import { toBase64, utf8Encode } from './bytes';

export const AUTH_URL = 'https://openrouter.ai/auth';
export const KEYS_URL = 'https://openrouter.ai/api/v1/auth/keys';
export const MODELS_URL = 'https://openrouter.ai/api/v1/models';
export const API_URL = 'https://openrouter.ai/api/v1';
export const CALLBACK = 'prekladac://openrouter';

type Fetch = (url: string, init?: { method?: string; headers?: Record<string, string>; body?: string }) => Promise<{ ok: boolean; status: number; text(): Promise<string> }>;

const b64url = (b: Uint8Array) => toBase64(b).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

function randomBytes(n: number): Uint8Array {
  const out = new Uint8Array(n);
  const c = (globalThis as any).crypto;
  if (c?.getRandomValues) c.getRandomValues(out);
  else for (let i = 0; i < n; i++) out[i] = Math.floor(Math.random() * 256);
  // přimíchá čas, kdyby náhoda nebyla dobrá
  const mix = sha256(utf8Encode(`${Date.now()}:${Math.random()}:${b64url(out)}`));
  for (let i = 0; i < n; i++) out[i] ^= mix[i % mix.length];
  return out;
}

/** (code_verifier, code_challenge S256) */
export function pkcePair(): { verifier: string; challenge: string } {
  const verifier = b64url(randomBytes(64)).slice(0, 86);
  return { verifier, challenge: challengeOf(verifier) };
}

export const challengeOf = (verifier: string) => b64url(sha256(utf8Encode(verifier)));

export function authUrl(challenge: string, callback = CALLBACK): string {
  return `${AUTH_URL}?callback_url=${encodeURIComponent(callback)}&code_challenge=${encodeURIComponent(challenge)}&code_challenge_method=S256`;
}

export const isOpenRouterCallback = (url?: string | null) => !!url && url.toLowerCase().startsWith(CALLBACK);

/** Kód z adresy „prekladac://openrouter?code=…“ / „http://localhost:3000/?code=…“, nebo samotný vložený kód. */
export function codeFromText(text: string): string {
  const t = (text || '').trim();
  const m = /[?&]code=([^&#\s]+)/.exec(t);
  if (m) return decodeURIComponent(m[1]);
  return t && !/[\/\s]/.test(t) && t.length >= 8 ? t : '';
}

export function errorFromUrl(url: string): string {
  const m = /[?&]error=([^&#\s]+)/.exec(url || '');
  return m ? decodeURIComponent(m[1]) : '';
}

/** Kód → API klíč. */
export async function exchangeCode(code: string, verifier: string, f: Fetch = fetch as unknown as Fetch): Promise<string> {
  let r;
  try {
    r = await f(KEYS_URL, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ code, code_verifier: verifier, code_challenge_method: 'S256' }) });
  } catch (e: any) {
    throw new Error(`OpenRouter není dostupný (${e?.message ?? e}). Zkontrolujte internet.`);
  }
  const text = await r.text();
  if (!r.ok) {
    if (r.status === 400 || r.status === 403) throw new Error('OpenRouter kód nepřijal (vypršel nebo už byl použit) – přihlaste se znovu.');
    throw new Error(`OpenRouter: chyba ${r.status}. ${text.slice(0, 200)}`);
  }
  let key = '';
  try {
    key = JSON.parse(text).key ?? '';
  } catch {
    /* text */
  }
  if (!key) throw new Error('OpenRouter: místo klíče přišla neočekávaná odpověď – zkuste se přihlásit znovu.');
  return key;
}

// modely, které umějí dobře česky / překládat – nahoru nabídky (ostatní podle velikosti kontextu)
const GOOD = ['deepseek', 'gemma', 'llama', 'qwen', 'mistral', 'gpt-oss', 'glm', 'kimi', 'nemotron'];
const NOT_TEXT = ['lyria', 'image', 'tts', 'audio', 'embed', 'guard', 'moderation', 'whisper', 'veo', 'imagen'];

function isFree(m: any): boolean {
  if (String(m?.id ?? '').endsWith(':free')) return true;
  const p = m?.pricing ?? {};
  return Number(p.prompt ?? 1) === 0 && Number(p.completion ?? 1) === 0;
}

/** Textové modely zdarma (id, popis) – stejné pořadí jako ve Windows. */
export function freeModels(models: any[]): { id: string; label: string }[] {
  const rows: { rank: number; ctx: number; id: string; label: string }[] = [];
  for (const m of models ?? []) {
    const id = String(m?.id ?? '');
    const low = id.toLowerCase();
    if (!id || !isFree(m) || NOT_TEXT.some((w) => low.includes(w))) continue;
    const arch = m.architecture ?? {};
    const outs: string[] = arch.output_modalities ?? ['text'];
    if (outs.length !== 1 || outs[0] !== 'text' || !(arch.input_modalities ?? ['text']).includes('text')) continue;
    const ctx = Number(m.context_length ?? 0) || 0;
    const name = String(m.name ?? id);
    let label = ctx ? `${name} – ${Math.floor(ctx / 1000)} tis. kontextu` : name;
    let rank = GOOD.some((g) => low.includes(g)) ? 1 : 2;
    if (low.startsWith('openrouter/')) {
      rank = 0;
      label = `${name} – sám vybere dostupný model zdarma (nejjistější)`;
    }
    rows.push({ rank, ctx, id, label });
  }
  rows.sort((a, b) => a.rank - b.rank || b.ctx - a.ctx || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return rows.map(({ id, label }) => ({ id, label }));
}

export async function fetchFreeModels(f: Fetch = fetch as unknown as Fetch): Promise<{ id: string; label: string }[]> {
  let r;
  try {
    r = await f(MODELS_URL);
  } catch (e: any) {
    throw new Error(`OpenRouter není dostupný (${e?.message ?? e}).`);
  }
  if (!r.ok) throw new Error(`OpenRouter: seznam modelů nejde načíst (chyba ${r.status}).`);
  return freeModels(JSON.parse(await r.text()).data ?? []);
}
