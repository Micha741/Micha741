# Plán: Ollama pro Android aplikaci (odloženo – uživatel nejdřív testuje)

Domluveno 5. 12. 2026. Integrovat až po vyzkoušení, jak Ollama funguje na počítači.

## 1. Služba „Ollama v počítači“ (Android, `prekladac-android/src/core/translate.ts`)
- Nová služba bez API klíče: pole **Adresa počítače s Ollamou** (např. `http://muj-pc:11434`), tlačítko **Otestovat**,
  výběr modelu ze seznamu stažených modelů (`GET /api/tags`), překlad přes `/api/chat` (JSON, `num_ctx` podle délky
  textu jako ve Windows `free_engines.OllamaEngine`), po výpadku počkat a pokračovat.
- Spojení přes virtuální síť **Tailscale** (zdarma pro nekomerční použití, jméno počítače místo IP, doma i venku).
  Tailscale NENÍ součástí aplikace – aplikace zná jen adresu, takže funguje i s Headscale / NetBird / WireGuard
  (pro firmy a další šíření).
- Na počítači: proměnná prostředí `OLLAMA_HOST=0.0.0.0`, restart Ollamy, povolit ve firewallu (soukromá síť).
- Krátký návod v aplikaci (Tailscale na PC i telefon, stejný účet, adresa `http://<jméno-pc>:11434`).
- `usesCleartextTraffic` je v app.json už zapnuté (http v domácí / Tailscale síti).
- Dnes už jde obejít přes „OpenRouter / OpenAI-kompatibilní“: adresa `http://<ip>:11434/v1`, model `gemma3:12b`,
  klíč libovolný (např. `ollama`).

## 2. Volitelně model přímo v telefonu (později)
- Jen gemma3:4b (~2,5–3 GB GGUF, stahovat na požádání, ne v APK); vyžaduje ≥ 8 GB RAM. 12b do telefonu ne.
- Nativní modul llama.cpp (např. llama.rn) – APK z GitHub Actions (job `native`).
- Záložní režim: počítač dosažitelný → 12b na PC, jinak stažený 4b v telefonu.
- Zjistit od uživatele typ telefonu a RAM.

## Licence
- Gemma (Gemma Terms of Use, ne OSI) – model do programu nevkládat, každý si ho stáhne sám.
- Ollama MIT, Tailscale klienti BSD-3 (služba: bezplatný plán jen nekomerčně), Headscale BSD-3.

---

# Plán: obrázky, komiks a video (navazuje na vícehlasou audioknihu, domluveno 6. 12. 2026)
1. Ilustrace ke kapitolám a scénám – AI rozdělí kapitolu na scény a napíše popisy obrázků; kreslí Gemini
   (placené) nebo Stable Diffusion v počítači (zdarma, RTX 3050 ~10–30 s/obrázek). Potíž: stejný vzhled postav.
2. Komiks – scény + texty do bublin (z repliky a mluvčích z vícehlasé audioknihy, modul cast.py).
3. Video „živá kniha“ – ilustrace s pomalým přibližováním + vícehlasá audiokniha + titulky → MP4.

---

# Nápad: „prostředí příběhu“ v popisu obrázků (komiks, obrázkový film) – domluveno 10. 12. 2026
Dnes AI píše popis obrázku z textu panelu / scény, předchozího děje, seznamu postav z osnovy, názvu knihy, stylu
a vlastního popisu. NEbere původní zadání knihy ani shrnutí osnovy → může nakreslit jinou dobu, místo, roční období.
1. Kniha napsaná v programu: přidat do popisu obrázku pár vět „prostředí příběhu“ (doba, místo, roční období,
   atmosféra) ze shrnutí osnovy / zadání – krátce, ať nepřehluší obsah panelu.
2. Komiks / film bez napsané knihy (otevřený EPUB/DOCX, přepis audioknihy): osnova ani zadání nejsou – prostředí
   by napsala AI z prvních kapitol, nebo by ho zadal uživatel do pole „Prostředí příběhu“ (jednou pro celou knihu).

---

# Nápady z porovnání s konkurencí (10. 12. 2026)
Konkurence: Calibre Ebook Translator, Tolmach, BookTrans, Inkora, Immersive Translate (překlad knih);
Sudowrite, Novelcrafter, Plottr (psaní); BookNPC, Bookworm (audio/čtení). Hotové jsou body označené ✓.
1. ✓ Kontrola souvislosti knihy (rozpory mezi kapitolami, nedotažené linky) – 🧭 Souvislost a děj.
2. ✓ Časová osa a mapa děje (postavy po kapitolách) – 🧭 Souvislost a děj.
3. ✓ Zvuky na pozadí audioknihy a filmu (déšť, hrom, kroky… + otevřená knihovna vlastních zvuků, hudba).
4. Dvojjazyčná e-kniha (originál a překlad odstavec po odstavci / vedle sebe) – EPUB, DOCX, PDF; na učení jazyků.
5. Karty postav s portrétem: jednou nakreslený vzhled postavy (Stable Diffusion / Gemini) se použije u všech
   obrázků komiksu a filmu, ať postava vypadá pořád stejně; v kartě jméno, popis, hlas audioknihy.
6. Export pro Amazon KDP a tisk: PDF se spadávkou a zrcadlenými okraji, obálka s hřbetem podle počtu stran,
   EPUB podle požadavků KDP, kontrola před nahráním.
7. Android: stejné funkce jako ve Windows tam, kde to dává smysl (souvislost a děj, zvuky audioknihy).
8. Další podkresy: možnost stáhnout zvuky z bezplatných knihoven (Freesound – CC0) přímo z programu;
   automatický návrh zvuků podle textu kapitoly (AI pozná „pršelo“, „cválal“ → déšť, kopyta).
9. Souvislost a děj: z rozporu jedním klikem „✨ Opravit“ (přepis jen dotčeného odstavce s náhledem);
   časová osa jako graf (čas příběhu vodorovně, postavy jako linky).

# Nápad: obrázky v nafocených stránkách a skenech (dotaz 10. 12. 2026)
Dnes OCR (Tesseract, Gemini, Claude) z fotky / skenu / PDF bez textové vrstvy přenese jen TEXT – ilustrace,
fotky a grafy na stránce se do výsledku (DOCX, EPUB…) nepřenesou. (EPUB, DOCX a další e-knihy si obrázky
při překladu nechávají.)
✓ Gemini hotovo (10. 12. 2026): obrázky se vyříznou a vloží do DOCX. ODLOŽENO: Tesseract (a Claude), PDF skeny.
Řešení: Gemini / Claude vrátí kromě bloků textu i obdélníky obrázků na stránce (souřadnice v procentech) →
program je vyřízne z původní fotky (PIL) a vloží do DOCX na správné místo mezi odstavce (popisek pod obrázkem
se přeloží). U Tesseractu najít netextové oblasti z rozvržení stránky (méně spolehlivé) nebo volba „vložit celou
stránku jako obrázek za text“.

---

# Nápad: FLUX na víc než ilustrace knih (dotaz 10. 12. 2026)
FLUX.1 schnell (Apache 2.0 – obrázky jde použít i komerčně; FLUX.1 dev jen nekomerčně) je obecný model na
kreslení. Co by šlo v programu využít později:
1. Nápisy ve scéně: krátké texty (1–3 slova, nejlépe bez diakritiky) v uvozovkách v popisu obrázku, např.
   cedule „HOSPODA“. Důležité texty (bubliny, obálka, text ve filmu) dál kreslí program sám – správná čeština.
2. Design her: koncepty postav a prostředí, pozadí pro 2D hry / vizuální novely, ikony předmětů a kouzel,
   herní karty, textury (navazující bez švů – doplněk / úprava), pixel art a sprity přes LoRA.
3. Další použití: plakáty a obrázky na sociální sítě (propagace knihy), storyboard k filmu, návrhy log,
   úprava fotek (dokreslení, výměna pozadí, „v tomto stylu“ – potřebuje doplňky).
Potíže, které by bylo potřeba vyřešit:
- stejný vzhled postavy napříč obrázky (LoRA natrénovaná na postavu / referenční obrázek) – stejný problém
  jako u komiksu, viz nápad „karty postav s portrétem“;
- průhledné pozadí (sprity, ikony) – FLUX ho nekreslí, odstranit pozadí dodatečně (např. rembg);
- animace (snímky pohybu) zatím nespolehlivé.

---

# Hotovo: vlastní hlas Piper (.onnx) ve čtečce pro Android (27. 12. 2026, verze 1.2.1)

- Modul `prekladac-android/modules/piper-tts` (sherpa-onnx 1.13.8 – poslední s espeak-ng; stáhne se při sestavení),
  údaje pro sherpa-onnx se připíšou na konec .onnx (`src/core/piper.ts`), Windows posílá hlas tlačítkem
  „📱 Poslat hlas do telefonu“ (`cloud_sync.send_voice`). Zbývá: ukázka hlasu při výběru, audiokniha v telefonu.

---

# Plán: nahrávací studio a LED mikrofonu pro Android (odloženo – nejdřív doladit Windows, domluveno 16. 12. 2026)

- Android zatím nahrávací studio nemá. Nejdřív samotné studio jako ve Windows (`prekladac/qt_voice_studio.py`,
  `voice_studio.py`): věty z knihy, nahrát / stop, poslech, kontrola kvality (hlasitost, výška hlasu, rychlost čtení),
  písmo posuvníkem, export ZIP pro trénování hlasu Piper. Nahrávání přes expo-audio (WAV 22 050 Hz mono).
- Potom LED mikrofonu Maono PD200X podle stavu (zelená připraveno, červená nahrává, modrá uloženo, žlutá
  zkontrolujte) – mikrofon přes USB OTG, vlastní nativní modul (Android USB Host API, HID výstupní zpráva 65 B,
  stejný protokol jako `prekladac/mic_led.py`, podle projektu pd200x – licence MIT). Povolení k USB zařízení si
  Android vyžádá při připojení.
- Vyžaduje nové sestavení APK (nativní modul) – jen až to uživatel odsouhlasí.

---

# Nápad: oprava karty postavy podle slovní výtky (zatím ne – domluveno 21. 12. 2026)

- Na kartě postavy / místa tlačítko „💬 Nelíbí se mi…“: uživatel napíše, co je špatně („vypadá moc staře“,
  „vlasy mají být kratší“). AI (služba pro popisy) podle výtky přepíše vzhled v 👤 Postavy (Jméno: vzhled | oblečení)
  a kartu nakreslí znovu.
- Na rozdíl od ✏ Upravit (jen Gemini a FLUX.1 Kontext) by fungovalo se všemi kreslicími modely, protože mění popis.
- Volitelně: AI s obrázky (Gemini, Claude, Ollama s modelem pro obrázky) se podívá i na nepovedenou kartu,
  aby věděla, co přesně opravit.

# Nápad: Ollama se spustí sama, až je potřeba (HOTOVO 21. 12. 2026)

- Dnes musí Ollama běžet sama (ikona v systémové liště). Nově: když program Ollamu potřebuje a server
  na adrese neodpovídá, najde `ollama.exe` (obvykle `%LOCALAPPDATA%\Programs\Ollama\ollama.exe`, nebo cesta
  v nastavení / PATH) a spustí `ollama serve` skrytě na pozadí (bez okna), počká až odpoví (~několik s).
- Při zavření programu Ollamu ukončit jen tehdy, když ji spustil program sám (cizí běžící Ollamu nechat).
- Volba v nastavení: „Spouštět Ollamu jen když je potřeba“ + tip vypnout Ollamě automatické spuštění
  s Windows (Nastavení Windows → Aplikace → Po spuštění).
- Když Ollama není nainstalovaná: srozumitelná hláška s odkazem na stažení.

# Nápad: rychlejší FLUX na pomalém disku a s málo pamětí (zatím ne – domluveno 21. 12. 2026)

- Zjištěno u uživatele: 12 GB RAM, plotnový HDD (systémový disk i se stránkovacím souborem), čtení 2–6 MB/s
  při 73 % aktivním čase. sd-cli se spouští pro každý obrázek znovu → FLUX (~7 GB) se z disku načítá
  u každého obrázku; do mezipaměti Windows se nevejde.
- Načíst FLUX jen jednou pro celou dávku (sd-server ze stable-diffusion.cpp, pokud ho použitá verze má; model
  zůstane v grafické kartě, další obrázky jdou rovnou). Ověřit nejdřív, co verze sd-cli v programu umí.
- Přísnější kontrola paměti: při těsné paměti (dostupná RAM jen kolem hranice) rovnou SD-Turbo.
- Hlídání zaseknutí: 3 min bez jediného kroku kreslení → zastavit FLUX a nakreslit SD-Turbem (s ⚠ v záznamu).
- Ukládat výstup sd-cli do souboru (pro hledání chyb).
- Uživatel plánuje přeinstalovat PC na jiný (SSD) disk – pak to nemusí být potřeba.

- **Hudba k audioknize (OpenRouter – Google Lyria 3):** krátká znělka na začátek/konec audioknihy nebo kapitoly a tichý hudební podkres podle popisu nálady (posílá se jen popis, ne text knihy). Lyria tvoří asi 30s klipy; ověřit cenu (preview může být dočasně zdarma) a dostupnost při nastavení soukromí účtu (Lyria běží jen přes Google AI Studio, které se při „bezpečném uchovávání“ vypíná). Návrh uživatele 26. 12. 2026.

- **Krátké videoklipy místo obrázků v Obrázkovém filmu (Google Veo):** scéna by dostala pár sekund pohyblivého videa podle obrázku nebo popisu. Veo je placené (nemá bezplatnou úroveň), za vteřinu videa se platí – nejdřív ověřit cenu a dostupnost; jen popis scény, ne celý text knihy. Návrh uživatele 26. 12. 2026.

- **Vydání na Amazon KDP (inspirace kurzem „AI Knižný Stroj“, 26. 12. 2026):**
  - *Tiskové PDF pro KDP:* zvolený formát (6×9″, 5,5×8,5″, A5…), okraje podle počtu stran, zrcadlové okraje, vložená písma, bez spadávky.
  - *Obálka pro tisk:* přední + hřbet + zadní strana; šířka hřbetu z počtu stran a papíru (KDP: bílý 0,002252″/str., krémový 0,0025″/str.), 0,125″ spadávka, místo pro čárový kód.
  - *Podklady pro výpis (listing):* popis knihy pro Amazon (HTML, max. 4000 znaků), 7 klíčových slov (do 50 znaků), návrh 3 kategorií, podtitul – AI z osnovy.
  - *Rozbor trhu (ručně, bez stahování z Amazonu – zakazují to podmínky):* uživatel vloží text recenzí konkurenčních knih → AI shrne „co čtenářům chybělo“ a navrhne, co do osnovy přidat. Kalkulačka honoráře (60 % u tisku minus tisk, 35/70 % e‑kniha) a orientace podle BSR.
  - *Kontrola před nahráním:* prohlášení o obsahu z AI (KDP se ptá), počet stran, kontrola obrázků 300 DPI.

- **Qwen-Image-2.1 jako další model na kreslení (alternativa k FLUX, návrh uživatele 30. 12. 2026):** https://huggingface.co/Qwen/Qwen-Image-2.1 – kreslicí část má jen **7 mld. parametrů** (32 vrstev DiT); soubory v BF16: model 14,2 GB, textový kodér 17,5 GB (4 části), dekodér 1,35 GB. Zmenšené verze (Q4) by měly mít asi 4 GB model + asi 5 GB kodér – podobně jako FLUX, tedy by šel i na RTX 3050 8 GB / 12 GB RAM (s úsporným kodérem). Umí kreslení i úpravy podle až 10 referenčních obrázků (karty postav jako FLUX Kontext), průhledné pozadí (RGBA), lepší text v obrázku. Před přidáním ověřit:
  - *Licence:* „Qwen Research License“ – nejspíš jen nekomerční (jako FLUX Kontext), přečíst LICENSE a uvést u volby.
  - *Podpora ve stable-diffusion.cpp:* 2.1 má novou architekturu (vlastní QwenImage21Pipeline v diffusers) – je potřeba, aby ji sd.cpp uměl; na Hugging Face je přes 200 zmenšených verzí, vybrat GGUF, která v sd.cpp běží.
  - *Rozlišení:* model je dělaný na 2048×2048 – pro rychlost kreslit menší (jako FLUX 896×512) a ověřit kvalitu.
  - Jako FLUX: kontrola paměti před kreslením a záloha sd-turbo, modely si uživatel stáhne sám (nebalit do instalátoru).
