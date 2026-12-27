import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addImage, coverKind, cropRect, emptyBook, imageAsCover, insertImage, insertImages, listImages, replaceImage, watermarkBook, type Book } from '../src/core/book';
import { cp1250Decode, decodeAny, fromBase64, toBase64, utf8Decode, utf8Encode } from '../src/core/bytes';
import { readBook, writeBook, bookPlainText } from '../src/core/formats';
import { compressPalmDoc, decompressPalmDoc, readPdb } from '../src/core/palmdoc';
import { pdfHtml } from '../src/core/pdf';
import { isOverloaded, makeTranslator, rankGeminiModels, translateBook, type Translator } from '../src/core/translate';
import { checkLabel, runningLabel } from '../src/core/updates';
import { imageSize } from '../src/core/docx';

// malé „obrázky“ se správnou hlavičkou (rozměry 120×80)
function png(): Uint8Array {
  const d = new Uint8Array(40);
  d.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 0x49, 0x48, 0x44, 0x52]);
  new DataView(d.buffer).setUint32(16, 120);
  new DataView(d.buffer).setUint32(20, 80);
  return d;
}
function jpeg(): Uint8Array {
  return Uint8Array.from([0xff, 0xd8, 0xff, 0xc0, 0, 17, 8, 0, 80, 0, 120, 3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1, 0xff, 0xd9]);
}

const TEXTS = [
  ['Bouře zuřila nad mořem. Žluťoučký kůň úpěl ďábelské ódy.', 'Tomáš se díval z okna – „kde je děda?“'],
  ['Na půdě ležela stará mapa.'],
  ['Tajemství bylo odhaleno. Konec.'],
];

function sample(withImages = true): Book {
  const b = emptyBook('Strážce majáku');
  b.author = 'Jan Novák';
  b.chapters = TEXTS.map((ps, i) => ({ title: ['Bouře', 'Mapa', 'Návrat'][i], blocks: ps.map((text) => ({ type: 'p' as const, text })) }));
  if (withImages) {
    b.cover = addImage(b, jpeg());
    insertImage(b, 1, addImage(b, png()), 'end');
  }
  return b;
}

function texts(b: Book) {
  return b.chapters.map((c) => c.blocks.filter((x) => x.type === 'p').map((x) => (x as any).text));
}

test('utf8, cp1250, base64', () => {
  const s = 'Příliš žluťoučký kůň 😀 €';
  assert.equal(utf8Decode(utf8Encode(s)), s);
  assert.equal(cp1250Decode(Uint8Array.from([0xe8, 0xf8, 0xec, 0x9a, 0x9e, 0xf9])), 'čřěšžů');
  assert.equal(decodeAny(Uint8Array.from([0x9e, 0x6c, 0x75, 0x9d, 0x6f, 0x75, 0xe8, 0x6b, 0xfd])), 'žluťoučký');
  const bytes = Uint8Array.from({ length: 300 }, (_, i) => (i * 7) & 255);
  for (const n of [0, 1, 2, 3, 299, 300]) assert.deepEqual(fromBase64(toBase64(bytes.subarray(0, n))), bytes.subarray(0, n));
});

test('PalmDOC komprese tam a zpět', () => {
  const text = utf8Encode('Bouře zuřila nad mořem. '.repeat(150) + 'Konec \x01\x02 ÿ');
  const chunk = text.subarray(0, 4096);
  const c = compressPalmDoc(chunk);
  assert.ok(c.length < chunk.length / 2, 'opakovaný text se má zmenšit');
  assert.deepEqual(decompressPalmDoc(c), chunk);
  const rnd = Uint8Array.from({ length: 4096 }, (_, i) => (i * 2654435761) >>> 24);
  assert.deepEqual(decompressPalmDoc(compressPalmDoc(rnd)), rnd);
});

test('rozměry obrázků', () => {
  assert.deepEqual(imageSize(png()), { w: 120, h: 80 });
  assert.deepEqual(imageSize(jpeg()), { w: 120, h: 80 });
});

for (const fmt of ['epub', 'docx', 'mobi', 'kniha'] as const) {
  test(`${fmt}: zápis a zpětné čtení zachová kapitoly, text a obrázky`, async () => {
    const src = sample();
    const data = await writeBook(src, fmt);
    const name = fmt === 'kniha' ? 'kniha.kniha.json' : `kniha.${fmt}`;
    const back = await readBook(data, name);
    assert.equal(back.title, 'Strážce majáku');
    assert.equal(back.author, 'Jan Novák');
    assert.deepEqual(back.chapters.map((c) => c.title), ['Bouře', 'Mapa', 'Návrat']);
    assert.deepEqual(texts(back), TEXTS);
    assert.ok(back.cover && back.images[back.cover], 'obálka');
    assert.equal(back.images[back.cover!].mime, 'image/jpeg');
    const img = back.chapters[1].blocks.find((b) => b.type === 'img') as any;
    assert.ok(img && back.images[img.name]?.mime === 'image/png', 'obrázek v kapitole 2');
  });
}

test('MOBI: hlavička, obsah s odkazy (filepos) a záznamy obrázků', async () => {
  const data = await writeBook(sample(), 'mobi');
  const pdb = readPdb(data);
  assert.equal(pdb.type + pdb.creator, 'BOOKMOBI');
  const r0 = pdb.records[0];
  assert.equal(String.fromCharCode(...r0.subarray(16, 20)), 'MOBI');
  const dv = new DataView(r0.buffer, r0.byteOffset);
  const textRecs = dv.getUint16(8);
  const firstImage = dv.getUint32(16 + 92);
  assert.equal(firstImage, textRecs + 1);
  assert.deepEqual(pdb.records[firstImage], jpeg()); // obálka je první obrázek
  const html = utf8Decode(Uint8Array.from(pdb.records.slice(1, 1 + textRecs).flatMap((r) => [...decompressPalmDoc(r)])));
  for (const m of html.matchAll(/filepos=(\d{10})/g)) {
    const pos = parseInt(m[1], 10);
    const at = utf8Decode(utf8Encode(html).subarray(pos, pos + 4));
    assert.ok(at === '<h2>', `odkaz filepos ${pos} míří na nadpis, ne na „${at}“`);
  }
  assert.equal(String.fromCharCode(...pdb.records[pdb.records.length - 1]), '\xe9\x8e\r\n');
});

test('PDB (PalmDoc) a TXT: text a kapitoly', async () => {
  for (const fmt of ['pdb', 'txt'] as const) {
    const back = await readBook(await writeBook(sample(false), fmt), `kniha.${fmt}`);
    assert.deepEqual(back.chapters.map((c) => c.title), ['Bouře', 'Mapa', 'Návrat'], fmt);
    assert.deepEqual(texts(back), TEXTS, fmt);
  }
});

test('TXT ve starém kódování Windows a bez kapitol', async () => {
  const b = await readBook(Uint8Array.from([...'Moje kniha\n\nKapitola 1\n\n'].map((c) => c.charCodeAt(0)).concat([0x8e, 0x6c, 0x75, 0x9d, 0x6f, 0x75, 0xe8, 0x6b, 0xfd])), 'stara.txt');
  assert.equal(b.title, 'Moje kniha');
  assert.equal((b.chapters[0].blocks[0] as any).text, 'Žluťoučký');
  const one = await readBook(utf8Encode('Povídka\n\nPrvní.\n\nDruhý.\n'), 'p.txt');
  assert.equal(one.chapters.length, 1);
  assert.deepEqual(texts(one), [['První.', 'Druhý.']]);
});

test('projekt z desktopového Překladače (text i HTML z editoru)', async () => {
  const proj = {
    language: 'čeština', words: 1000, outline: { title: 'Kniha', chapters: [{ title: 'Jedna', summary: '' }, { title: 'Dva', summary: '' }] },
    chapters: [{ text: 'Ahoj.\n\n[[STRANA]]\n\nSvěte.', summary: '' }, { text: 'x', html: '<p>Odstavec <b>tučně</b>.</p><p><img src="obr.png" width="400"/></p>', summary: '' }],
    images: { 'obr.png': toBase64(png()) },
  };
  const b = await readBook(utf8Encode(JSON.stringify(proj)), 'k.kniha.json');
  assert.deepEqual(b.chapters[0].blocks.map((x) => x.type), ['p', 'pb', 'p']);
  assert.deepEqual(b.chapters[1].blocks, [{ type: 'p', text: 'Odstavec tučně.' }, { type: 'img', name: 'obr.png', width: 400 }]);
});

test('PDF HTML obsahuje obálku, obsah a obrázky jako data URI', () => {
  const h = pdfHtml(sample());
  assert.ok(h.includes('data:image/jpeg;base64,') && h.includes('data:image/png;base64,'));
  assert.ok(h.includes('<h2>Obsah</h2>') && h.includes('3. Návrat'));
});

test('překlad knihy: dávky, dlouhé odstavce, obrázky zůstanou', async () => {
  const calls: string[][] = [];
  const tr: Translator = {
    maxChars: 60,
    maxItems: 3,
    async translate(t) {
      calls.push(t);
      return t.map((x) => x.toUpperCase());
    },
  };
  const src = sample();
  src.chapters[2].blocks.push({ type: 'p', text: 'Velmi dlouhá věta číslo jedna. Druhá věta je tu také. Třetí věta končí knihu!' });
  const progress: number[] = [];
  const out = await translateBook(src, tr, 'en', (p) => progress.push(p.done / p.total));
  assert.equal(out.title, 'STRÁŽCE MAJÁKU');
  assert.equal(out.chapters[0].title, 'BOUŘE');
  assert.equal((out.chapters[2].blocks[1] as any).text, 'VELMI DLOUHÁ VĚTA ČÍSLO JEDNA. DRUHÁ VĚTA JE TU TAKÉ. TŘETÍ VĚTA KONČÍ KNIHU!');
  assert.ok(calls.every((c) => c.length <= 3 && c.join('').length <= 60 + 60));
  assert.equal(out.language, 'en');
  assert.equal(src.chapters[0].title, 'Bouře', 'původní kniha se nezmění');
  assert.ok(out.chapters[1].blocks.some((b) => b.type === 'img'));
  assert.equal(progress[progress.length - 1], 1);
});

test('Google (zdarma): požadavek a rozdělení odpovědi', async () => {
  let url = '';
  const fake = (async (u: string) => {
    url = u;
    const q = decodeURIComponent(/q=(.*)$/.exec(u)![1]);
    return new Response(JSON.stringify([[[q.replace(/a/g, 'A'), q]]]), { status: 200 });
  }) as unknown as typeof fetch;
  const tr = makeTranslator('google', 'de', {}, fake);
  assert.deepEqual(await tr.translate(['ahoj', 'mapa']), ['Ahoj', 'mApA']);
  assert.ok(url.includes('tl=de'));
  const bad = (async () => new Response('{"error":{"message":"bad key"}}', { status: 403 })) as unknown as typeof fetch;
  await assert.rejects(makeTranslator('deepl', 'cs', { deeplKey: 'x:fx' }, bad).translate(['a']), /klíč/);
});

test('prostý text knihy', () => {
  const t = bookPlainText(sample());
  assert.ok(t.startsWith('Strážce majáku\nJan Novák\n\n\n1. Bouře'));
  assert.ok(t.includes('[obrázek]'));
});

// ------------------------------------------------------------ skiny
import JSZip from 'jszip';
import { BUILTIN_SKINS, readSkinFile, SkinError, TOKENS } from '../src/core/skins';

test('vestavěné skiny mají všechny barvy', () => {
  assert.deepEqual(BUILTIN_SKINS.map((s) => s.id).slice(0, 4), ['default', 'dark', 'sepia', 'contrast']);
  for (const s of BUILTIN_SKINS) assert.deepEqual(Object.keys(s.colors).sort(), [...TOKENS].sort());
});

test('skin ze souboru .skin (stejný formát jako Windows)', async () => {
  const zip = new JSZip();
  zip.file('Les/skin.json', JSON.stringify({ name: 'Les', author: 'Já', base: 'dark', colors: { accent: '#22C55E', window: 'nesmysl' }, images: { logo: 'logo.png' } }));
  zip.file('Les/logo.png', new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]));
  const skin = await readSkinFile(await zip.generateAsync({ type: 'uint8array' }), 'les.skin');
  assert.equal(skin.id, 'user:les');
  assert.equal(skin.colors.accent, '#22c55e');
  assert.equal(skin.colors.window, BUILTIN_SKINS[1].colors.window);
  assert.ok(skin.logo?.startsWith('data:image/png;base64,'));
  await assert.rejects(readSkinFile(new Uint8Array([1, 2, 3]), 'x.skin'), SkinError);
  const bad = new JSZip();
  bad.file('readme.txt', 'x');
  await assert.rejects(readSkinFile(await bad.generateAsync({ type: 'uint8array' }), 'x.skin'), /skin\.json/);
});

// ------------------------------------------------------------ offline v telefonu (ML Kit) – s náhradou modulu
import { setOfflineBackend } from '../src/core/translate';

test('offline překlad: pozná jazyk jednou, přeskočí stejný jazyk, srozumitelné chyby', async () => {
  const calls: string[] = [];
  setOfflineBackend({
    identifyLanguage: async (t) => (calls.push('id:' + t.slice(0, 5)), 'de'),
    translate: async (texts, src, dst, wifi) => (calls.push(`${src}>${dst}:${wifi}`), texts.map((t) => `[${t}]`)),
  });
  const tr = makeTranslator('offline', 'cs', {});
  assert.deepEqual(await tr.translate(['Hallo', 'Welt']), ['[Hallo]', '[Welt]']);
  assert.deepEqual(await tr.translate(['Buch']), ['[Buch]']);
  assert.deepEqual(calls, ['id:Hallo', 'de>cs:true', 'de>cs:true']);
  const same = makeTranslator('offline', 'de', { offlineWifiOnly: false });
  assert.deepEqual(await same.translate(['Hallo']), ['Hallo']);
  setOfflineBackend({ identifyLanguage: async () => 'und', translate: async () => { throw new Error('Waiting for wifi to download'); } });
  await assert.rejects(makeTranslator('offline', 'cs', {}).translate(['x']), /Wi-Fi/);
  setOfflineBackend(null);
  assert.throws(() => makeTranslator('offline', 'cs', {}), /Expo Go/);
});

// ------------------------------------------------------------ čtečka, knihovna, hledání
import { blockText, bookProgress, chapterHtml, DEFAULT_PREFS, parseReaderMessage, searchBook } from '../src/core/reader';
import { deserializeBook, fileNameFromUrl, serializeBook, sniffBookExt } from '../src/core/library';
import { gutendexUrl, parseGutendex, SOURCES } from '../src/core/sources';

test('čtečka: HTML kapitoly s odstavci, obálkou a ovládáním', () => {
  const book = emptyBook('Kniha <A&B>');
  book.chapters = [
    { title: 'První', blocks: [{ type: 'h', text: 'Úvod' }, { type: 'p', text: 'Ahoj <svět> & "lidi"' }, { type: 'pb' }] },
    { title: 'Druhá', blocks: [{ type: 'p', text: 'x'.repeat(300) }] },
  ];
  book.cover = addImage(book, new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1]), 'image/png');
  const html = chapterHtml(book, 0, { ...DEFAULT_PREFS, theme: 'night', size: 22 }, 0.5);
  assert.match(html, /<p data-i="1">Ahoj &lt;svět&gt; &amp; &quot;lidi&quot;<\/p>/);
  assert.match(html, /figure class="cover"/);
  assert.match(html, /font-size:22px/);
  assert.match(html, /readerGo\(0.5\)/);
  assert.doesNotMatch(chapterHtml(book, 1, DEFAULT_PREFS), /figure class="cover"/);
  assert.equal(blockText(book, 0, 1), 'Ahoj <svět> & "lidi"');
  assert.equal(blockText(null, 0, 1), '');
  assert.equal(bookProgress(book, 0, 0), 0);
  assert.equal(bookProgress(book, 1, 1), 1);
  assert.ok(bookProgress(book, 1, 0) > 0.1 && bookProgress(book, 1, 0) < 0.9);
  assert.deepEqual(parseReaderMessage('{"type":"para","i":3,"text":"x"}'), { type: 'para', i: 3, text: 'x' });
  assert.equal(parseReaderMessage('nesmysl'), null);
});

test('knihovna: uložení knihy beze ztrát a rozpoznání typu souboru', async () => {
  const book = emptyBook('Kniha');
  book.author = 'Autor';
  book.chapters = [{ title: 'K', blocks: [{ type: 'h', text: 'N', level: 2 }, { type: 'p', text: 'Text' }, { type: 'pb' }, { type: 'img', name: 'a.png' }] }];
  addImage(book, new Uint8Array([0x89, 0x50, 0x4e, 0x47, 9, 8]), 'image/png');
  const back = deserializeBook(serializeBook(book));
  assert.deepEqual(back.chapters, book.chapters);
  assert.deepEqual(Object.values(back.images)[0].data, Object.values(book.images)[0].data);
  assert.equal(sniffBookExt(await writeBook(book, 'epub')), 'epub');
  assert.equal(sniffBookExt(await writeBook(book, 'mobi')), 'mobi');
  assert.equal(sniffBookExt(await writeBook(book, 'docx')), 'docx');
  assert.equal(sniffBookExt(utf8Encode('%PDF-1.4')), 'pdf');
  assert.equal(sniffBookExt(utf8Encode('Obyčejný text')), 'txt');
  // soubor bez přípony (z jiné aplikace) se otevře podle obsahu
  const opened = await readBook(await writeBook(book, 'epub'), 'document:1234');
  assert.equal(opened.title, 'Kniha');
  assert.equal(fileNameFromUrl('https://x.cz/a/Kniha%20ukazka.epub?y=1'), 'Kniha ukazka.epub');
  assert.equal(fileNameFromUrl('https://www.gutenberg.org/ebooks/84', 'epub'), '84.epub');
});

test('hledání: Gutendex a odkazy na obchody a knihovny', () => {
  const r = parseGutendex({ next: null, results: [
    { id: 84, title: 'Frankenstein', authors: [{ name: 'Shelley, Mary Wollstonecraft' }], languages: ['en'], download_count: 5, formats: { 'application/epub+zip': 'https://www.gutenberg.org/ebooks/84.epub3.images', 'image/jpeg': 'https://x/84.jpg' } },
    { id: 1, title: 'Bez EPUB', authors: [], languages: ['en'], formats: { 'text/plain': 'x' } },
  ] });
  assert.equal(r.books.length, 1);
  assert.equal(r.books[0].authors, 'Mary Wollstonecraft Shelley');
  assert.equal(gutendexUrl('čapek r.u.r.', 'cs'), 'https://gutendex.com/books/?search=%C4%8Dapek%20r.u.r.&languages=cs');
  const ids = SOURCES.map((s) => s.id);
  for (const id of ['alza', 'amazon', 'gplay', 'kosmas', 'martinus', 'mkp', 'kjm', 'plzen', 'cbvk', 'smashwords']) assert.ok(ids.includes(id), id);
  for (const s of SOURCES) assert.match(s.url('Babička Němcová'), /^https:\/\/[^ ]+$/);
  assert.match(SOURCES.find((s) => s.id === 'kosmas')!.url('Babička'), /site%3Akosmas\.cz/);
});

// ------------------------------------------------------------ čtení PDF
import { readFileSync } from 'node:fs';
import { deflateSync } from 'node:zlib';
import { readPdf } from '../src/core/pdfread';

function checkKniha(b: Book) {
  assert.deepEqual(b.chapters.map((c) => c.title.replace(/^Kapitola \d+\.\s*/, '')).length, 3);
  const paras = b.chapters.flatMap((c) => c.blocks).filter((x) => x.type === 'p') as { text: string }[];
  for (const p of paras) {
    assert.match(p.text, /^Odstavec \d\.\d+\. Příliš žluťoučký kůň úpěl ďábelské ódy/, p.text.slice(0, 80));
    assert.match(p.text, /Konec odstavce\.$/, p.text.slice(-80));
    assert.ok(!/Konec odstavce\. /.test(p.text), 'dva odstavce slepené');
    assert.ok(!/‐ |- [a-zá-ž]/.test(p.text), 'rozdělené slovo');
  }
  return paras.length;
}

test('PDF z LibreOffice, Qt (Překladač ve Windows) a Chromia (knižní sazba)', () => {
  const lo = readPdf(new Uint8Array(readFileSync('tests/fixtures/kniha-libreoffice.pdf')), 'kniha.pdf');
  assert.equal(checkKniha(lo), 24);
  const qt = readPdf(new Uint8Array(readFileSync('tests/fixtures/kniha-qt.pdf')), 'kniha.pdf');
  assert.equal(checkKniha(qt), 24); // Qt kreslí schovaný řádek z předchozí stránky – nesmí se zdvojit
  const ch = readPdf(new Uint8Array(readFileSync('tests/fixtures/kniha-chromium.pdf')), 'kniha.pdf');
  assert.equal(checkKniha(ch), 30); // odsazené odstavce bez mezer, záhlaví a čísla stránek, dělení slov
  assert.ok(!ch.chapters.some((c) => c.blocks.some((b) => b.type === 'p' && /Kůň a louka – román/.test(b.text))), 'záhlaví zůstalo');
  assert.equal(ch.chapters[0].title, 'Kapitola o koni číslo 1');
});

function makePdf(objects: string[], extra: Uint8Array[] = []): Uint8Array {
  // jednoduché PDF sestavené ručně (obj. 1 = katalog); extra = binární proudy vložené místo @@n@@
  let out = '%PDF-1.5\n';
  const parts: (string | Uint8Array)[] = [];
  objects.forEach((o, i) => {
    const m = /@@(\d+)@@/.exec(o);
    if (m) {
      const [a, b] = o.split(m[0]);
      parts.push(`${i + 1} 0 obj\n${a}`, extra[+m[1]], `${b}\nendobj\n`);
    } else parts.push(`${i + 1} 0 obj\n${o}\nendobj\n`);
  });
  parts.push('trailer\n<< /Root 1 0 R >>\n%%EOF\n');
  const chunks = [out, ...parts].map((p) => (typeof p === 'string' ? Uint8Array.from(p, (c) => c.charCodeAt(0) & 255) : p));
  const res = new Uint8Array(chunks.reduce((a, c) => a + c.length, 0));
  let o = 0;
  for (const c of chunks) {
    res.set(c, o);
    o += c.length;
  }
  return res;
}

test('PDF: jednoduché písmo s WinAnsi a Differences, TJ s mezerami, objektový proud', () => {
  // „Žluťoučký kůň“ – ť, č, ů přes /Differences, ostatní WinAnsi (Ž = 0x8E, ý = 0xFD)
  const content = 'BT /F1 12 Tf 72 700 Td (\x8Elu\x01ou\x02k\xFD) Tj [() -300 (k) 0 (\x03\xF2)] TJ 0 -16 Td (Druh\xFD \xF8\xE1dek.) Tj ET';
  const s = Uint8Array.from(content, (c) => c.charCodeAt(0));
  const font = '<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman /Encoding << /BaseEncoding /WinAnsiEncoding /Differences [1 /tcaron /ccaron 3 /uring 242 /ncaron 248 /rcaron] >> >>';
  const pdf = makePdf([
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
    `<< /Length ${s.length} >>\nstream\n@@0@@\nendstream`,
    font,
  ], [s]);
  const b = readPdf(pdf, 'test.pdf');
  const text = b.chapters.flatMap((c) => c.blocks).map((x: any) => x.text).join('\n');
  assert.match(text, /Žluťoučký kůň/);
  assert.match(text, /Druhý řádek\./);
  // stejné PDF s fontem a stránkou uvnitř komprimovaného objektového proudu (objekty 6 a 7)
  const page = '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 7 0 R >> >> /Contents 4 0 R >>';
  const objs = `6 0 7 ${page.length + 1} `;
  const stm = deflateSync(Buffer.from(objs + page + '\n' + font, 'latin1'));
  const cs = deflateSync(Buffer.from(s));
  const pdf2 = makePdf([
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [6 0 R] /Count 1 >>',
    `<< /Type /ObjStm /N 2 /First ${objs.length} /Filter /FlateDecode /Length ${stm.length} >>\nstream\n@@0@@\nendstream`,
    `<< /Filter /FlateDecode /Length ${cs.length} >>\nstream\n@@1@@\nendstream`,
  ], [new Uint8Array(stm), new Uint8Array(cs)]);
  const b2 = readPdf(pdf2, 'test2.pdf');
  assert.match(b2.chapters.flatMap((c) => c.blocks).map((x: any) => x.text).join('\n'), /Žluťoučký kůň[\s\S]*Druhý řádek/);
});

test('PDF: zašifrované a sken bez textu dají srozumitelnou chybu', async () => {
  const enc = makePdf(['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [] /Count 0 >>']);
  const withEncrypt = Uint8Array.from([...enc.subarray(0, enc.length - 20), ...Uint8Array.from('trailer << /Root 1 0 R /Encrypt 9 0 R >>\n', (c) => c.charCodeAt(0))]);
  assert.throws(() => readPdf(withEncrypt, 'a.pdf'), /DRM/); // šifrování, které nejde přečíst (např. Adobe DRM)
  const scan = makePdf([
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R >>',
    '<< /Length 22 >>\nstream\nq 595 0 0 842 0 0 cm Q\nendstream',
  ]);
  assert.throws(() => readPdf(scan, 'sken.pdf'), /sken/);
  // readBook pozná PDF i bez přípony
  const b = await readBook(new Uint8Array(readFileSync('tests/fixtures/kniha-libreoffice.pdf')), 'stazeny-soubor');
  assert.equal(b.chapters.length, 3);
});

// ------------------------------------------------------------ našeptávač
import { addToHistory, mergeSuggestions, parseGoogleBooks, parseOpenLibrary, suggestionQuery } from '../src/core/sources';

test('našeptávač: historie, knihovna a katalog bez duplicit, bez ohledu na diakritiku', () => {
  const web = parseGoogleBooks({ items: [
    { volumeInfo: { title: 'Babička', authors: ['Božena Němcová'] } },
    { volumeInfo: { title: 'Babička ', authors: ['Božena Němcová'] } },
    { volumeInfo: { title: 'Babička a vnoučata', authors: [] } },
    { volumeInfo: {} },
  ] });
  assert.equal(web.length, 3);
  const local = [
    { title: 'babicka nemcova', author: '', from: 'history' as const },
    { title: 'Válka s mloky', author: 'Karel Čapek', from: 'history' as const },
    { title: 'Babička', author: 'Božena Němcová', from: 'library' as const },
  ];
  const s = mergeSuggestions('babič', local, web);
  assert.deepEqual(s.map((x) => `${x.from}:${x.title}`), ['history:babicka nemcova', 'library:Babička', 'web:Babička a vnoučata']);
  assert.equal(suggestionQuery(s[1]), 'Babička Němcová');
  assert.equal(suggestionQuery(s[0]), 'babicka nemcova');
  assert.deepEqual(parseOpenLibrary({ docs: [{ title: 'R.U.R.', author_name: ['Karel Čapek'] }] }), [{ title: 'R.U.R.', author: 'Karel Čapek', from: 'web' }]);
  let h = addToHistory(undefined, ' Čapek ');
  h = addToHistory(h, 'Hašek');
  h = addToHistory(h, 'čapek');
  assert.deepEqual(h, ['čapek', 'Hašek']);
  for (let i = 0; i < 30; i++) h = addToHistory(h, `kniha ${i}`);
  assert.equal(h.length, 15);
});

test('čtečka: hledání v knize bez ohledu na diakritiku, označené odstavce, skok na odstavec', () => {
  const book = emptyBook('K');
  book.chapters = [
    { title: 'Jedna', blocks: [{ type: 'p', text: 'Žluťoučký kůň úpěl.' }, { type: 'p', text: 'Nic.' }] },
    { title: 'Dvě', blocks: [{ type: 'h', text: 'Kůň' }, { type: 'p', text: 'Další KŮŇ a ještě jeden kun.' }] },
  ];
  const hits = searchBook(book, 'kun');
  assert.deepEqual(hits.map((h) => [h.chapter, h.i, h.match]), [[0, 0, 'kůň'], [1, 0, 'Kůň'], [1, 1, 'KŮŇ'], [1, 1, 'kun']]);
  assert.equal(hits[2].before, 'Další ');
  assert.deepEqual(searchBook(book, 'k'), []);
  const html = chapterHtml(book, 0, DEFAULT_PREFS, { block: 1 }, [{ i: 1, color: "g" }]);
  assert.match(html, /<p data-i="1" class="mk mk-g">Nic\.<\/p>/);
  assert.match(html, /readerGo\(\{"block":1\}\)/);
});

test('PDF chráněné jen proti tisku/kopírování (prázdné heslo) se otevře, s heslem ne', () => {
  for (const f of ['chranene-rc4.pdf', 'chranene-aes128.pdf', 'chranene-aes256.pdf']) {
    assert.equal(checkKniha(readPdf(new Uint8Array(readFileSync(`tests/fixtures/${f}`)), f)), 24, f);
  }
  assert.throws(() => readPdf(new Uint8Array(readFileSync('tests/fixtures/heslo.pdf')), 'heslo.pdf'), /heslem/);
});

test('šifrovací funkce odpovídají standardu', async () => {
  const { createHash, createCipheriv } = await import('node:crypto');
  const { md5, sha256, sha384, sha512, aesCbcDecrypt, aesCbcEncrypt } = await import('../src/core/crypto');
  const d = utf8Encode('Příliš žluťoučký kůň'.repeat(17));
  for (const [n, f] of [['md5', md5], ['sha256', sha256], ['sha384', sha384], ['sha512', sha512]] as const)
    assert.equal(Buffer.from(f(d)).toString('hex'), createHash(n).update(d).digest('hex'), n);
  const key = new Uint8Array(32).map((_, i) => i * 7), iv = new Uint8Array(16).map((_, i) => i);
  const c = createCipheriv('aes-256-cbc', key, iv);
  const enc = Buffer.concat([c.update(d), c.final()]);
  assert.deepEqual(Buffer.from(aesCbcDecrypt(key, iv, new Uint8Array(enc))), Buffer.from(d));
  const c2 = createCipheriv('aes-128-cbc', key.subarray(0, 16), iv);
  c2.setAutoPadding(false);
  const block = d.subarray(0, 64);
  assert.deepEqual(Buffer.from(aesCbcEncrypt(key.subarray(0, 16), iv, block)), Buffer.concat([c2.update(block), c2.final()]));
});

test('hledání: výsledky z katalogu Google Books (cena, ukázka, volné dílo ke stažení)', async () => {
  const { parseGoogleBooksFull, googleBooksUrl } = await import('../src/core/sources');
  const r = parseGoogleBooksFull({ items: [
    { id: 'a', volumeInfo: { title: 'Babička', authors: ['Božena Němcová'], language: 'cs', imageLinks: { thumbnail: 'http://books.google.com/x.jpg' }, description: '<p>Obrazy <b>venkovského</b> života</p>' },
      saleInfo: { saleability: 'FOR_SALE', retailPrice: { amount: 149, currencyCode: 'CZK' }, buyLink: 'https://play.google.com/store/books/details?id=a' },
      accessInfo: { publicDomain: false, viewability: 'PARTIAL', webReaderLink: 'http://play.google.com/books/reader?id=a' } },
    { id: 'b', volumeInfo: { title: 'Pride and Prejudice' }, saleInfo: { saleability: 'FREE' }, accessInfo: { publicDomain: true, viewability: 'ALL_PAGES', epub: { isAvailable: true, downloadLink: 'http://books.google.com/b.epub' } } },
    { id: 'c', volumeInfo: {} },
  ] });
  assert.equal(r.length, 2);
  assert.equal(r[0].price, '149 Kč');
  assert.equal(r[0].cover, 'https://books.google.com/x.jpg');
  assert.equal(r[0].description, 'Obrazy venkovského života');
  assert.equal(r[0].download, undefined);
  assert.match(r[0].preview!, /^https:/);
  assert.equal(r[1].price, 'zdarma');
  assert.equal(r[1].download, 'https://books.google.com/b.epub');
  assert.match(googleBooksUrl('babička', 'cs'), /langRestrict=cs/);
});

test('slovníček: bez duplicit, nejnovější nahoře, export', async () => {
  const { addVocab, vocabText } = await import('../src/core/library');
  let list = addVocab([], { word: 'Pferd', translation: 'kůň', sentence: 'Das Pferd läuft.', book: 'K', from: 'de', to: 'cs', at: 1 });
  list = addVocab(list, { word: 'Haus', translation: 'dům', sentence: '', book: 'K', from: 'de', to: 'cs', at: 2 });
  list = addVocab(list, { word: 'pferd', translation: 'kůň', sentence: 'Ein Pferd.', book: 'K', from: 'de', to: 'cs', at: 3 });
  assert.deepEqual(list.map((v) => v.word), ['pferd', 'Haus']);
  assert.equal(vocabText(list), 'pferd\tkůň\tEin Pferd.\nHaus\tdům\n');
});

test('PDF s heslem: bez hesla dotaz, špatné heslo, správné heslo uživatele i vlastníka', () => {
  const tries = (f: string, pw: string) => {
    try {
      return `ok${readPdf(new Uint8Array(readFileSync(`tests/fixtures/${f}`)), f, pw).chapters.length}`;
    } catch (e: any) {
      return e.needsPassword ? (e.wrong ? 'spatne' : 'chybi') : e.message;
    }
  };
  for (const f of ['heslo-aes256.pdf', 'heslo-rc4.pdf']) {
    assert.equal(tries(f, ''), 'chybi', f);
    assert.equal(tries(f, 'nevim'), 'spatne', f);
    assert.equal(tries(f, 'Žluťoučký kůň'), 'ok3', f); // heslo uživatele s diakritikou
    assert.equal(tries(f, 'majitel'), 'ok3', f); // heslo vlastníka
  }
  assert.equal(tries('heslo.pdf', 'tajne'), 'ok3');
});

test('oříznutí: vystředěný výřez se zvoleným poměrem stran', () => {
  assert.deepEqual(cropRect(1024, 1024, 2 / 3), { originX: 170, originY: 0, width: 683, height: 1024 });
  assert.deepEqual(cropRect(1024, 1536, 2 / 3), { originX: 0, originY: 0, width: 1024, height: 1536 }); // už je 2:3
  assert.deepEqual(cropRect(800, 600, 1), { originX: 100, originY: 0, width: 600, height: 600 });
  assert.deepEqual(cropRect(600, 800, 16 / 9), { originX: 0, originY: 231, width: 600, height: 338 });
});

test('více obrázků najednou v pořadí výběru, obrázek jako obálka, úprava dat bez změny názvu', () => {
  const book: Book = emptyBook('Kniha');
  book.chapters = [{ title: 'Jedna', blocks: [{ type: 'p', text: 'Text.' }] }];
  const a = addImage(book, png(), 'image/png'), b = addImage(book, png(), 'image/png');
  insertImages(book, 0, [a, b], 'start');
  assert.deepEqual(book.chapters[0].blocks.filter((x) => x.type === 'img').map((x) => (x as { name: string }).name), [a, b]);
  const c = addImage(book, png(), 'image/png'), d = addImage(book, png(), 'image/png');
  insertImages(book, 0, [c, d], 'end');
  assert.deepEqual(listImages(book).map((x) => x.name), [a, b, c, d]);
  imageAsCover(book, c);
  assert.ok(book.cover && book.cover !== c && book.images[book.cover]);
  assert.ok(book.images[c], 'obrázek v kapitole zůstane');
  const jpg = new Uint8Array([0xff, 0xd8, 0xff, 1, 2, 3]);
  replaceImage(book, a, jpg);
  assert.equal(book.images[a].mime, 'image/jpeg');
  assert.equal(book.images[a].data, jpg);
});

const META = { subtitle: 'Podtitul', publisher: 'Vydavatel', date: '2025-03-01', isbn: '978-80-1', description: 'Krátká anotace.',
  subjects: 'fantasy, dobrodružství', series: 'Sága', series_index: '2', rights: '© Autor' };
const META_BACK: Record<string, (keyof typeof META)[]> = {
  epub: ['subtitle', 'publisher', 'date', 'isbn', 'description', 'subjects', 'series', 'series_index', 'rights'],
  kniha: ['subtitle', 'publisher', 'date', 'isbn', 'description', 'subjects', 'series', 'series_index', 'rights'],
  docx: ['subtitle', 'subjects', 'description', 'isbn', 'series', 'series_index'],
  mobi: ['publisher', 'description', 'isbn', 'subjects', 'rights'],
};
for (const fmt of ['epub', 'docx', 'mobi', 'kniha'] as const) {
  test(`${fmt}: metadata (karta Metadata) se uloží a načtou zpět`, async () => {
    const src = sample();
    src.meta = { ...META };
    const back = await readBook(await writeBook(src, fmt), fmt === 'kniha' ? 'k.kniha.json' : `k.${fmt}`);
    const want = Object.fromEntries(META_BACK[fmt].map((k) => [k, META[k]]));
    assert.deepEqual(back.meta, want);
    assert.deepEqual(back.chapters.map((c) => c.title), ['Bouře', 'Mapa', 'Návrat'], 'kapitoly beze ztráty');
  });
}

test('obálka nebo název: s obálkou bez titulní strany, bez obálky jen název', async () => {
  const JSZip = (await import('jszip')).default;
  const opfOf = async (b: Book) => {
    const z = await JSZip.loadAsync(await writeBook(b, 'epub'));
    return { opf: await z.file('OEBPS/content.opf')!.async('string'), title: !!z.file('OEBPS/title.xhtml'), svg: !!z.file('OEBPS/images/cover.svg') };
  };
  const withCover = sample();
  assert.equal(coverKind(withCover), 'image');
  let r = await opfOf(withCover);
  assert.ok(!r.title && !r.svg && r.opf.includes('<dc:title>Strážce majáku</dc:title>'), 'obrázek obálky: název jen v metadatech');
  const text = sample(false);
  assert.equal(coverKind(text), 'text');
  r = await opfOf(text);
  assert.ok(!r.title && r.svg, 'obálka s názvem: bez další titulní strany');
  const none = { ...sample(false), coverMode: 'none' as const };
  assert.equal(coverKind(none), 'none');
  r = await opfOf(none);
  assert.ok(r.title && !r.svg, 'bez obálky jen titulní strana s názvem');
  assert.ok(!pdfHtml(withCover).includes('class="titlepage"') && pdfHtml(none).includes('class="titlepage"') && !pdfHtml(none).includes('class="cover"'));
  for (const b of [withCover, text, none]) {
    const back = await readBook(await writeBook(b, 'mobi'), 'k.mobi');
    assert.deepEqual(back.chapters.map((c) => c.title), ['Bouře', 'Mapa', 'Návrat']);
  }
  const docx = await readBook(await writeBook(withCover, 'docx'), 'k.docx');
  assert.ok(docx.cover, 'obálka DOCX se pozná i bez titulní strany');
});

test('vodoznak: věta „Licence pro“ na konci každé kapitoly, originál beze změny', () => {
  const b = sample(false);
  const w = watermarkBook(b, 'Jana Nováková');
  assert.ok(w.chapters.every((c) => { const last = c.blocks[c.blocks.length - 1]; return last.type === 'p' && last.text.startsWith('Licence pro: Jana Nováková'); }));
  assert.equal(w.meta?.rights, 'Licence pro: Jana Nováková');
  assert.ok(!b.chapters[0].blocks.some((x) => x.type === 'p' && x.text.startsWith('Licence pro')));
  assert.equal(watermarkBook(b, '  '), b);
});

test('hledání: Open Library (volné dílo ke stažení, výpůjčka = DRM) a Wikizdroje (bez kapitol a rozcestníků)', async () => {
  const { parseOpenLibraryFull, parseWikisourceSearch, opensLabel, wikisourceChapterOrder, wikisourceClean } = await import('../src/core/sources');
  const ol = parseOpenLibraryFull({ docs: [
    { key: '/works/OL1W', title: 'Frankenstein', author_name: ['Mary Shelley'], ebook_access: 'public', ia: ['frank1818'], cover_i: 7 },
    { key: '/works/OL2W', title: 'Nová kniha', ebook_access: 'borrowable', ia: ['nova'] },
    { key: '/works/OL3W', title: 'Jen katalog', ebook_access: 'no_ebook' },
  ] });
  assert.equal(ol[0].download, 'https://archive.org/download/frank1818/frank1818.epub');
  assert.equal(opensLabel(ol[0]), '✓ otevře Překladač');
  assert.equal(ol[1].drm, 'drm');
  assert.ok(!ol[1].download && opensLabel(ol[1]).includes('DRM'));
  assert.equal(ol[2].drm, 'none');
  const ws = parseWikisourceSearch({ query: { search: [{ title: 'Babička', pageid: 1 }, { title: 'Babička/I', pageid: 2 }, { title: 'Kytice (rozcestník)', pageid: 3 }] } });
  assert.deepEqual(ws.map((b) => b.download), ['wikisource:cs:Babička']);
  const order = wikisourceChapterOrder('Babička', {
    text: '<a href="/wiki/Babi%C4%8Dka/I" title="Babička/I">I</a><a title="Babička/II">II</a><a title="Babička/IV">IV</a><a title="Babička/III">III</a><a title="Jiná">x</a>',
    links: ['Babička/I', 'Babička/II', 'Babička/III', 'Babička/IV', 'Babička/IX', 'Jiná'].map((t) => ({ ns: 0, title: t, exists: true })),
  });
  assert.deepEqual(order, ['Babička/I', 'Babička/II', 'Babička/IV', 'Babička/III', 'Babička/IX']);
  const clean = wikisourceClean('<div class="ws-noexport"><div>Navigace</div>skryto</div><p>Text kapitoly.</p><span class="mw-editsection">[upravit]</span><sup class="reference">[1]</sup>');
  assert.equal(clean, '<p>Text kapitoly.</p>');
});

test('Wikizdroje: kniha z hlavní stránky a kapitol v pořadí obsahu', async () => {
  const { wikisourceBook, parseWikisourceLink } = await import('../src/core/wikisource');
  assert.deepEqual(parseWikisourceLink('wikisource:cs:Babička'), { lang: 'cs', title: 'Babička' });
  const pages: Record<string, any> = {
    'Babička': { title: 'Babička', text: '<a title="Babička/II">II</a><a title="Babička/I">I</a>', links: [{ ns: 0, title: 'Babička/I' }, { ns: 0, title: 'Babička/II' }] },
    'Babička/I': { title: 'Babička/I', text: '<div class="ws-header">hlavička</div><p>Byla jednou jedna babička.</p>' },
    'Babička/II': { title: 'Babička/II', text: '<p>Druhá kapitola.</p>' },
  };
  const get = async (url: string) => ({ parse: pages[decodeURIComponent(/page=([^&]+)/.exec(url)![1]).replace(/_/g, ' ')] });
  const b = await wikisourceBook(get, 'cs', 'Babička');
  assert.deepEqual(b.chapters.map((c) => c.title), ['II', 'I']);
  assert.equal((b.chapters[1].blocks[0] as any).text, 'Byla jednou jedna babička.');
  await assert.rejects(wikisourceBook(async () => ({ error: { info: 'Stránka neexistuje' } }), 'cs', 'X'), /Stránka neexistuje/);
});

test('čtečka: dvě stránky na šířku (lze vypnout) a začátek knihy podle obálky', () => {
  const b = sample(false);
  assert.ok(chapterHtml(b, 0, DEFAULT_PREFS).includes('@media (orientation:landscape){.pg{column-width:auto;column-count:2}}'));
  assert.ok(!chapterHtml(b, 0, { ...DEFAULT_PREFS, spread: false }).includes('column-count:2'));
  assert.ok(chapterHtml(b, 0, DEFAULT_PREFS).includes('figure class="cover"'), 'obálka s názvem');
  const none = chapterHtml({ ...b, coverMode: 'none' }, 0, DEFAULT_PREFS);
  assert.ok(none.includes('class="titlepg"') && none.includes('Strážce majáku') && !none.includes('figure class="cover"'), 'bez obálky jen název');
  assert.ok(!chapterHtml(b, 1, DEFAULT_PREFS).includes('class="titlepg"'));
});

test('historie verzí: nejnovější záznam odpovídá verzi v app.json', async () => {
  const { ANDROID_HISTORY } = await import('../src/core/changelog');
  const app = JSON.parse(readFileSync(`${process.cwd()}/app.json`, 'utf8'));
  assert.equal(ANDROID_HISTORY[0].version, app.expo.version, 'nová verze v app.json musí mít záznam v src/core/changelog.ts');
  assert.ok(ANDROID_HISTORY.every((r) => r.items.length));
});

test('synchronizace: stejné klíče a slučování jako ve Windows (společné případy)', async () => {
  const { bookKey, mergeEntry } = await import('../src/core/sync');
  const cases = JSON.parse(readFileSync(`${process.cwd()}/../prekladac/tests/fixtures/sync_cases.json`, 'utf8'));
  for (const c of cases.keys) assert.equal(bookKey(c.title, c.author), c.key);
  for (const c of cases.merge) {
    assert.deepEqual(mergeEntry(c.a, c.b), c.expected, c.name);
    const back = mergeEntry(c.b, c.a);
    assert.deepEqual([back.bookmarks, back.highlights], [c.expected.bookmarks, c.expected.highlights]);
  }
});

test('synchronizace: přihlášení kódem a sync.json přes Google Disk (bez internetu)', async () => {
  const { GoogleDrive, bookKey } = await import('../src/core/sync');
  const files: Record<string, { name: string; data: Uint8Array; folder: boolean; parent: string }> = {};
  let pending = 1;
  const add = (name: string, data: Uint8Array, folder: boolean, parent = '') => { const id = `id${Object.keys(files).length + 1}`; files[id] = { name, data, folder, parent }; return id; };
  const res = (obj: unknown, status = 200) => { const raw = obj instanceof Uint8Array ? obj : new TextEncoder().encode(JSON.stringify(obj)); return { ok: status < 400, status, text: async () => new TextDecoder().decode(raw), arrayBuffer: async () => raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer }; };
  const fake = async (url: string, init: any = {}) => {
    const m = init.method ?? 'GET';
    if (url.includes('/device/code')) return res({ device_code: 'DEV', user_code: 'ABCD-EFGH', verification_url: 'https://www.google.com/device', interval: 5 });
    if (url.endsWith('/token')) {
      if (String(init.body).includes('device_code') && pending) { pending--; return res({ error: 'authorization_pending' }, 428); }
      return res({ access_token: 'AT', refresh_token: 'RT', expires_in: 3600 });
    }
    assert.equal(init.headers.Authorization, 'Bearer AT');
    if (m === 'GET' && url.includes('?q=')) {
      const q = decodeURIComponent(url.split('q=')[1].split('&')[0]);
      const list = Object.entries(files).filter(([, f]) => (q.includes(`name = '${f.name}'`) || !q.includes('name =')) && ((q.includes("folder'") && !q.includes('!=')) === f.folder) && (q.includes(`'${f.parent}' in parents`) || !q.includes('in parents')));
      return res({ files: list.map(([id, f]) => ({ id, name: f.name })) });
    }
    if (m === 'GET' && url.endsWith('alt=media')) return res(files[url.split('/files/')[1].split('?')[0]].data);
    if (m === 'POST' && !url.includes('upload')) return res({ id: add(JSON.parse(init.body).name, new Uint8Array(), true) });
    if (m === 'POST') {
      const text = new TextDecoder().decode(init.body);
      const meta = JSON.parse(text.split('\r\n\r\n')[1].split('\r\n--')[0]);
      const body = text.split('\r\n\r\n').slice(2).join('\r\n\r\n').split('\r\n--').slice(0, -1).join('\r\n--');
      return res({ id: add(meta.name, new TextEncoder().encode(body), false, meta.parents[0]) });
    }
    if (m === 'PATCH') { const id = url.split('/files/')[1].split('?')[0]; files[id].data = new Uint8Array(init.body); return res({ id }); }
    throw new Error(url);
  };
  const d = new GoogleDrive('cid', 'secret', '', fake as any);
  const s = await d.deviceStart();
  assert.equal(s.user_code, 'ABCD-EFGH');
  assert.equal(await d.devicePoll(s.device_code), false);
  assert.equal(await d.devicePoll(s.device_code), true);
  assert.equal(d.refreshToken, 'RT');
  const key = bookKey('Babička', 'Němcová');
  await d.sync({ books: { [key]: { title: 'Babička', author: 'Němcová', pos: { chapter: 2, fraction: 0.5, at: 10, device: 'Android' }, bookmarks: [], highlights: [], gone: {}, file: null } } });
  const d2 = new GoogleDrive('cid', 'secret', 'RT', fake as any);
  const merged = await d2.sync({ books: { [key]: { title: 'Babička', author: 'Němcová', pos: { chapter: 4, fraction: 0.1, at: 20, device: 'Windows' }, bookmarks: [], highlights: [], gone: {}, file: null } } });
  assert.equal(merged.books[key].pos!.device, 'Windows');
  assert.equal((await d.getState()).state.books[key].pos!.chapter, 4);
  const fid = await d.upload('babicka.epub', new Uint8Array([1, 2, 3]), 'application/epub+zip');
  assert.deepEqual([...(await d.download(fid))], [1, 2, 3]);
  assert.deepEqual((await d.listFiles()).map((f) => f.name).sort(), ['babicka.epub', 'sync.json']);
});

test('synchronizace: záznam v knihovně ↔ Disk (místo, záložky, označené podle textu odstavce)', async () => {
  const { applySyncToEntry, entryToSync, mergeEntry } = await import('../src/core/sync');
  const { newEntry } = await import('../src/core/library');
  const b = sample(false);
  const e = { ...newEntry(b, 'k1'), chapter: 0, fraction: 0.2, posAt: 100 };
  const fromWindows = { title: b.title, author: b.author, pos: { chapter: 2, fraction: 0.6, at: 500, device: 'Windows' },
    bookmarks: [{ chapter: 1, fraction: 0.5, label: 'Win', at: 400 }],
    highlights: [{ chapter: 0, text: TEXTS[0][1], color: 'b', note: 'z počítače', at: 450 }], gone: {}, file: { id: 'f9', name: 'k.epub', at: 1 } };
  const merged = mergeEntry(entryToSync(e), fromWindows);
  const { patch, moved } = applySyncToEntry(e, merged, b);
  assert.ok(moved);
  assert.deepEqual([patch.chapter, patch.fraction, patch.posAt], [2, 0.6, 500]);
  assert.equal(patch.highlights![0].i, 1, 'označený odstavec se najde podle textu');
  assert.equal(patch.highlights![0].color, 'b');
  assert.equal(patch.cloudFile!.id, 'f9');
  // v telefonu se četlo později → místo zůstane
  const later = applySyncToEntry({ ...e, posAt: 900 }, merged, b);
  assert.ok(!later.moved && later.patch.chapter === undefined);
});

test('Synology / WebDAV: složka Překladač, sync.json, knihy a srozumitelné chyby (bez serveru)', async () => {
  const { WebDav, parsePropfind } = await import('../src/core/sync');
  const files: Record<string, Uint8Array> = {};
  const dirs = new Set<string>();
  const auth = `Basic ${Buffer.from('mikes:heslo').toString('base64')}`;
  const res = (status: number, body: Uint8Array | string = '') => { const raw = typeof body === 'string' ? new TextEncoder().encode(body) : body; return { ok: status < 300, status, text: async () => new TextDecoder().decode(raw), arrayBuffer: async () => raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer }; };
  const fake = async (url: string, init: any = {}) => {
    if (init.headers.Authorization !== auth) return res(401);
    const path = decodeURIComponent(url.split(':8765')[1]);
    const m = init.method;
    if (m === 'MKCOL') { if (dirs.has(path)) return res(405); dirs.add(path); return res(201); }
    if (m === 'PUT') { files[path] = new Uint8Array(init.body); return res(201); }
    if (m === 'GET') return files[path] ? res(200, files[path]) : res(404);
    if (m === 'PROPFIND') return res(207, `<d:multistatus xmlns:d="DAV:"><d:response><d:href>${encodeURI(path)}</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>` +
      Object.keys(files).filter((p) => p.startsWith(path)).map((p) => `<d:response><d:href>${encodeURI(p)}</d:href><d:propstat><d:prop><d:getcontentlength>${files[p].length}</d:getcontentlength><d:resourcetype/></d:prop></d:propstat></d:response>`).join('') + '</d:multistatus>');
    throw new Error(m);
  };
  const w = new WebDav('nas:8765/home/', 'mikes', 'heslo', undefined, fake as any);
  assert.equal(w.base, 'https://nas:8765/home');
  await w.sync({ books: { 'kniha|': { title: 'Kniha', author: '', pos: { chapter: 1, fraction: 0.5, at: 10, device: 'Android' }, bookmarks: [], highlights: [], gone: {}, file: null } } });
  assert.ok(dirs.has('/home/Překladač/') && files['/home/Překladač/sync.json']);
  const id = await w.upload('Babička.epub', new Uint8Array([80, 75]), 'application/epub+zip');
  assert.deepEqual([...(await w.download(id))], [80, 75]);
  assert.deepEqual((await w.listFiles()).map((f) => f.name).sort(), ['Babička.epub', 'sync.json']);
  assert.equal((await w.getState()).state.books['kniha|'].pos!.chapter, 1);
  await assert.rejects(new WebDav('http://nas:8765/home', 'mikes', 'spatne', undefined, fake as any).getState(), /heslo/);
  assert.deepEqual(parsePropfind('<D:multistatus xmlns:D="DAV:"><D:response><D:href>/a/P%C5%99eklada%C4%8D/x%20y.epub</D:href><D:getcontentlength>5</D:getcontentlength></D:response></D:multistatus>'), [{ id: 'x y.epub', name: 'x y.epub', size: '5' }]);
});

test('text z fotky: odstavce z ML Kit, rozdělená slova, číslo stránky pryč, kniha a čtení přes Gemini', async () => {
  const { blocksToText, pagesToBook, aiOcr } = await import('../src/core/ocr');
  const text = blocksToText(['KAPITOLA PRVNÍ', 'Byl pozdní večer, první máj,\nvečerní máj, byl lásky čas. Hrdliččin zval ke lás-\nce hlas.', '17', 'Jean-\nPaul přišel.']);
  assert.equal(text, 'KAPITOLA PRVNÍ\n\nByl pozdní večer, první máj, večerní máj, byl lásky čas. Hrdliččin zval ke lásce hlas.\n\nJean- Paul přišel.');
  const book = pagesToBook([text, 'Druhá stránka.']);
  assert.ok(book.chapters.length >= 1 && book.title.startsWith('Text z fotky'));
  assert.ok(book.chapters.flatMap((c) => c.blocks).some((b) => b.type === 'p' && b.text === 'Druhá stránka.'));
  assert.throws(() => pagesToBook(['  ', '']), /nenašel žádný text/);
  let sent: any = null;
  const fake = async (url: string, init: any) => { sent = { url, body: JSON.parse(init.body), key: init.headers['x-goog-api-key'] }; return { ok: true, status: 200, text: async () => JSON.stringify({ candidates: [{ content: { parts: [{ text: 'Přečtený text.' }] } }] }) }; };
  assert.equal(await aiOcr('QUJD', { geminiKey: 'K' }, fake as any), 'Přečtený text.');
  assert.ok(sent.url.includes(':generateContent') && sent.key === 'K' && sent.body.contents[0].parts[0].inlineData.data === 'QUJD');
  await assert.rejects(aiOcr('QUJD', {}, fake as any), /Gemini nebo Claude/);
});

test('vstupy: http(s) doplnit, ID klienta Google dokončit, kontrola délky (stejně jako Windows)', async () => {
  const { readFileSync } = await import('node:fs');
  const inp = await import('../src/core/inputs');
  const c = JSON.parse(readFileSync(`${process.cwd()}/../prekladac/tests/fixtures/input_cases.json`, 'utf8').split('{G}').join(inp.GOOGLE_SUFFIX));
  for (const [i, o] of c.urls) assert.equal(inp.normalizeUrl(i), o, i);
  for (const [i, o] of c.client_ids) assert.equal(inp.normalizeGoogleClientId(i), o, i);
  for (const [i, o] of c.client_id_checks) {
    const w = inp.checkGoogleClientId(i);
    assert.ok(o ? w.includes(o) : w === '', `${i} → ${w}`);
  }
  for (const [i, o] of c.secret_checks) {
    const w = inp.checkGoogleSecret(i);
    assert.ok(o ? w.includes(o) : w === '', `${i} → ${w}`);
  }
});

test('přenos nastavení QR kódem: odkaz z Windows (settings_transfer.py) se přečte', async () => {
  const { readFileSync } = await import('node:fs');
  const tr = await import('../src/core/transfer');
  const c = JSON.parse(readFileSync(`${process.cwd()}/../prekladac/tests/fixtures/transfer_case.json`, 'utf8'));
  assert.ok(tr.isTransferLink(c.link));
  assert.deepEqual(tr.decodeTransfer(c.link), c.expected);
  assert.match(tr.describeTransfer(tr.decodeTransfer(c.link)), /Google Disk \(i přihlášení\), Synology/);
  assert.throws(() => tr.decodeTransfer('https://example.com'), /není kód/);
  assert.throws(() => tr.decodeTransfer(tr.TRANSFER_PREFIX + 'AAAA'), /poškozený/);
});

test('Gemini: přetížený model → zkusí jiné dostupné modely (nejlepší první, Gemma nakonec)', async () => {
  const gen = (id: string) => ({ name: `models/${id}`, supportedGenerationMethods: ['generateContent'] });
  assert.deepEqual(
    rankGeminiModels([gen('gemma-3-27b-it'), gen('gemini-2.5-flash'), gen('gemini-3.8-flash'), gen('gemini-3.1-pro'),
      gen('gemini-3.8-flash-lite'), gen('gemini-2.5-flash-image'), { name: 'models/text-embedding-004', supportedGenerationMethods: ['embedContent'] }]),
    ['gemini-3.8-flash', 'gemini-3.1-pro', 'gemini-3.8-flash-lite', 'gemini-2.5-flash', 'gemma-3-27b-it'],
  );
  assert.ok(isOverloaded(new Error('Gemini: chyba 503. The model is overloaded.')));
  assert.ok(!isOverloaded(new Error('Gemini: neplatný nebo chybějící klíč (403).')));
  const asked: string[] = [];
  const fake = (async (u: string) => {
    if (u.includes('/models?')) {
      return new Response(JSON.stringify({ models: [gen('gemini-3.8-flash'), gen('gemini-3.1-pro'), gen('gemma-3-27b-it')] }), { status: 200 });
    }
    const m = /models\/([^:]+):/.exec(u)![1];
    asked.push(m);
    if (m !== 'gemma-3-27b-it') return new Response('{"error":{"message":"The model is overloaded."}}', { status: 503 });
    return new Response(JSON.stringify({ candidates: [{ content: { parts: [{ text: '["Hallo"]' }] } }] }), { status: 200 });
  }) as unknown as typeof fetch;
  const tr = makeTranslator('gemini', 'de', { geminiKey: 'K' }, fake);
  assert.deepEqual(await tr.translate(['ahoj']), ['Hallo']);
  assert.deepEqual(asked, ['gemini-3.8-flash', 'gemini-3.1-pro', 'gemma-3-27b-it']);
  asked.length = 0;
  await tr.translate(['ahoj']); // další část rovnou funkčním modelem
  assert.deepEqual(asked, ['gemma-3-27b-it']);
  const bad = (async () => new Response('{"error":{"message":"bad"}}', { status: 403 })) as unknown as typeof fetch;
  await assert.rejects(makeTranslator('gemini', 'de', { geminiKey: 'K' }, bad).translate(['a']), /klíč/);
});

test('Aktualizace bez APK: srozumitelné texty', () => {
  assert.match(runningLabel({ isEnabled: false, isEmbeddedLaunch: true }), /vývojová/);
  assert.match(runningLabel({ isEnabled: true, isEmbeddedLaunch: true }), /z instalace/);
  assert.match(runningLabel({ isEnabled: true, isEmbeddedLaunch: false, createdAt: new Date(2026, 11, 27, 9, 5) }), /27\. 12\. 2026 09:05/);
  assert.match(checkLabel(false), /nejnovější/);
  assert.match(checkLabel(true), /stahuji/);
  assert.match(checkLabel(false, new Error('Network request failed')), /Bez internetu/);
});

test('Vlastní hlas Piper: tokens.txt, údaje pro sherpa-onnx a hlasy na Disku', async () => {
  const pp = await import('../src/core/piper');
  const cfg = pp.parsePiperConfig(JSON.stringify({
    audio: { sample_rate: 22050 }, espeak: { voice: 'cs' }, language: { code: 'cs_CZ', name_english: 'Czech' }, num_speakers: 1,
    phoneme_type: 'espeak', phoneme_id_map: { _: [0], ' ': [3], a: [14], '\n': [99] },
  }));
  assert.equal(pp.piperTokens(cfg), '_ 0\n  3\na 14\n');
  const meta = pp.piperMeta(cfg);
  assert.deepEqual([meta.comment, meta.voice, meta.language, meta.sample_rate, meta.n_speakers, meta.has_espeak], ['piper', 'cs', 'Czech', '22050', '1', '1']);
  // protobuf: pole 14 (0x72), délka, uvnitř klíč (0x0a) a hodnota (0x12)
  assert.deepEqual([...pp.onnxMetadataBytes({ k: 'v' })], [0x72, 6, 0x0a, 1, 0x6b, 0x12, 1, 0x76]);
  const big = pp.onnxMetadataBytes({ key: 'x'.repeat(200) });
  assert.deepEqual([...big.slice(0, 3)], [0x72, 0xd0, 0x01]); // délka 208 jako varint
  assert.throws(() => pp.parsePiperConfig('{"phoneme_id_map":{"a":[1]},"audio":{"sample_rate":22050},"phoneme_type":"pinyin"}'), /espeak/);
  assert.throws(() => pp.parsePiperConfig('nic'), /poškozený/);
  assert.throws(() => pp.parsePiperConfig('{"audio":{}}'), /phoneme_id_map/);
  assert.equal(pp.voiceName('cs_CZ-jirka-medium.onnx'), 'Jirka');
  assert.equal(pp.voiceName('muj_hlas.onnx'), 'Muj hlas');
  assert.equal(pp.voiceSlug('Můj hlas'), 'muj-hlas');
  const list = pp.cloudVoices([
    { id: '1', name: 'muj.onnx', size: '63000000' }, { id: '2', name: 'muj.onnx.json' }, { id: '3', name: 'sync.json' },
    { id: '4', name: 'sam.onnx' }, { id: '5', name: 'cs_CZ-jirka-medium.onnx' }, { id: '6', name: 'cs_CZ-jirka-medium.onnx.json' },
  ]);
  assert.deepEqual(list.map((v) => [v.name, v.onnx.id, v.json.id]), [['Jirka', '5', '6'], ['Muj', '1', '2']]);
  assert.ok(pp.isPiperVoice('piper:muj') && !pp.isPiperVoice('cs-cz-x-jfs-local') && !pp.isPiperVoice(undefined));
  assert.deepEqual(pp.splitSentences('Ahoj. Jak se máš?'), ['Ahoj. Jak se máš?']);
});

test('OpenRouter: přihlášení PKCE, výměna kódu za klíč a modely zdarma (jako ve Windows)', async () => {
  const orr = await import('../src/core/openrouter');
  // příklad z RFC 7636
  assert.equal(orr.challengeOf('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'), 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM');
  const { verifier, challenge } = orr.pkcePair();
  assert.ok(verifier.length >= 43 && verifier.length <= 128 && /^[A-Za-z0-9_-]+$/.test(verifier));
  assert.equal(challenge, orr.challengeOf(verifier));
  assert.notEqual(orr.pkcePair().verifier, verifier);
  const u = orr.authUrl(challenge);
  assert.ok(u.startsWith('https://openrouter.ai/auth?callback_url=prekladac%3A%2F%2Fopenrouter&code_challenge='));
  assert.ok(u.endsWith('&code_challenge_method=S256'));
  assert.ok(orr.isOpenRouterCallback('prekladac://openrouter?code=abc123456') && !orr.isOpenRouterCallback('prekladac://nastaveni?d=x'));
  assert.equal(orr.codeFromText('prekladac://openrouter?code=abc%2D123456'), 'abc-123456');
  assert.equal(orr.codeFromText('http://localhost:3000/?code=XYZ12345&state=1'), 'XYZ12345');
  assert.equal(orr.codeFromText(' rawcode123 '), 'rawcode123');
  assert.equal(orr.codeFromText('nic'), '');
  assert.equal(orr.errorFromUrl('prekladac://openrouter?error=access_denied'), 'access_denied');
  let sent: any = null;
  const ok = (async (url: string, init: any) => {
    sent = { url, ...init, body: JSON.parse(init.body) };
    return { ok: true, status: 200, text: async () => '{"key":"sk-or-v1-abc"}' };
  }) as any;
  assert.equal(await orr.exchangeCode('KOD', verifier, ok), 'sk-or-v1-abc');
  assert.equal(sent.url, orr.KEYS_URL);
  assert.deepEqual(sent.body, { code: 'KOD', code_verifier: verifier, code_challenge_method: 'S256' });
  const bad = (async () => ({ ok: false, status: 400, text: async () => '{}' })) as any;
  await assert.rejects(orr.exchangeCode('KOD', verifier, bad), /znovu/);
  const list = orr.freeModels([
    { id: 'openrouter/free', name: 'Free Models Router', pricing: { prompt: '0', completion: '0' }, context_length: 200000 },
    { id: 'x/obscure:free', name: 'Obscure', context_length: 500000 },
    { id: 'deepseek/deepseek-chat:free', name: 'DeepSeek', context_length: 64000 },
    { id: 'qwen/qwen3:free', name: 'Qwen', context_length: 128000 },
    { id: 'openai/gpt-5', name: 'Placený', pricing: { prompt: '0.001', completion: '0.002' } },
    { id: 'google/lyria:free', name: 'Hudba' },
    { id: 'x/img:free', name: 'Obrázky', architecture: { output_modalities: ['image'] } },
  ]);
  assert.deepEqual(list.map((m) => m.id), ['openrouter/free', 'qwen/qwen3:free', 'deepseek/deepseek-chat:free', 'x/obscure:free']);
  assert.match(list[0].label, /sám vybere/);
  assert.equal(list[1].label, 'Qwen – 128 tis. kontextu');
});

test('Gemini: 📋 Vybrat model – stejné pořadí a popisy jako ve Windows', async () => {
  const tr = await import('../src/core/translate');
  const gen = (id: string, displayName = id) => ({ name: `models/${id}`, displayName, supportedGenerationMethods: ['generateContent'] });
  const list = tr.geminiModelChoices([
    gen('gemma-3-27b-it'), gen('gemma-3-4b-it'), gen('gemini-2.5-pro'), gen('gemini-3.8-flash', 'Gemini 3.8 Flash'), gen('gemini-3.1-pro'),
    gen('gemini-3.8-flash-lite'), gen('gemini-flash-latest'), gen('gemini-3.9-flash-preview'), gen('gemini-argon-1'), gen('gemini-2.5-flash-image'),
  ]);
  assert.deepEqual(list.map((m) => m.id), [
    'gemini-3.9-flash-preview', 'gemini-flash-latest', 'gemini-3.8-flash', 'gemini-3.1-pro', 'gemini-3.8-flash-lite', 'gemini-2.5-pro',
    'gemini-argon-1', 'gemma-3-27b-it', 'gemma-3-4b-it',
  ]);
  assert.match(list[2].label, /^Gemini 3\.8 Flash – Flash – rychlý/);
  assert.match(list[0].label, /náhled/);
  assert.match(list[1].label, /vždy nejnovější/);
  await assert.rejects(tr.fetchGeminiModels(''), /Získat klíč/);
});

test('Klíče Gemini, OpenRouter a DeepL: kontrola počtu znaků a vyčištění po kopírování', async () => {
  const inp = await import('../src/core/inputs');
  const gem = 'AIza' + 'Sy'.padEnd(35, 'x');
  assert.equal(inp.checkGeminiKey(gem), '');
  assert.equal(inp.checkGeminiKey(''), '');
  assert.match(inp.checkGeminiKey(gem.slice(0, -2)), /chybí 2 znaky/);
  assert.match(inp.checkGeminiKey(gem + 'x'), /o 1 znak delší/);
  assert.match(inp.checkGeminiKey('sk-abc'), /začíná „AIza“/);
  assert.match(inp.checkGeminiKey(gem.slice(0, -1) + '!'), /nepovolený znak/);
  assert.equal(inp.checkGeminiKey(` ${gem.slice(0, 20)}\n${gem.slice(20)} `), ''); // zalomení z kopírování nevadí
  assert.equal(inp.cleanKey(` "${gem}"\n`), gem);
  const or = 'sk-or-v1-' + 'a1'.repeat(32);
  assert.equal(inp.checkOpenRouterKey(or), '');
  assert.match(inp.checkOpenRouterKey(or.slice(0, -5)), /chybí 5 znaků/);
  assert.equal(inp.checkOpenRouterKey('sk-deepseek-123'), ''); // jiná služba kompatibilní s OpenAI
  assert.match(inp.checkOpenRouterKey('sk-or-' + 'a'.repeat(64)), /sk-or-v1-/);
  assert.equal(inp.checkDeeplKey('0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0:fx'), '');
  assert.match(inp.checkDeeplKey('0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f:fx'), /36 znaků/);
});
