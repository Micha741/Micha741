"""Obsah nápovědy (levý panel → Nápověda, klávesa F1): popis programu a klávesové zkratky."""

# (oblast, [(zkratka, co dělá)])
SHORTCUTS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Celý program", [
        ("F1", "Nápověda (tato stránka)"),
        ("Ctrl+S", "Uložit (knihu na stránce Napsat knihu, v okně knihy, nastavení v Nastavení)"),
    ]),
    ("Překlad – seznam souborů", [
        ("Ctrl+A", "Vybrat všechny soubory v seznamu"),
        ("Ctrl+klik / Shift+klik", "Vybrat více souborů"),
        ("Delete", "Odebrat vybrané soubory ze seznamu"),
        ("Přetažení myší", "Přidat soubory nebo celou složku"),
    ]),
    ("Napsat knihu", [
        ("Ctrl+N", "Nová kniha"),
        ("Ctrl+O", "Otevřít knihu (projekt nebo hotovou knihu DOCX, EPUB, PDF…)"),
        ("Ctrl+S", "Uložit knihu"),
        ("Ctrl+Shift+S", "Uložit jako…"),
    ]),
    ("Okno knihy – úpravy", [
        ("Ctrl+S", "Uložit"),
        ("Ctrl+Shift+S", "Uložit jako… (DOCX, PDF, EPUB, MOBI, ODT, TXT…)"),
        ("Ctrl+P", "Tisk celé knihy"),
        ("Ctrl+Z / Ctrl+Y", "Zpět / Znovu"),
        ("Ctrl+X / Ctrl+C / Ctrl+V", "Vyjmout / Kopírovat / Vložit (Ctrl+V vloží i obrázek ze schránky)"),
        ("Ctrl+B / Ctrl+I / Ctrl+U", "Tučné / Kurzíva / Podtržené"),
        ("Shift+Enter", "Zalomit řádek (bez nového odstavce)"),
        ("Ctrl+Enter", "Zalomit stránku"),
        ("Ctrl+PgUp / Ctrl+PgDown", "Předchozí / další kapitola"),
        ("F9", "Zobrazit nebo skrýt panel kapitol"),
        ("F6", "Přepnout mezi úpravami a čtením"),
        ("Alt+←", "Zpět do hlavního okna (kniha se uloží)"),
        ("Pravé tlačítko na obrázku", "Velikost, celá stránka, oříznout, otočit, použít jako obálku"),
    ]),
    ("Okno knihy – hledání", [
        ("Ctrl+F", "Karta Hledání (označený text se doplní)"),
        ("Ctrl+H", "Najít a nahradit"),
        ("F3 / Shift+F3", "Další / předchozí výskyt"),
        ("Enter v poli Najít", "Najít další"),
    ]),
    ("Čtečka", [
        ("→ / ↓ / PgDown / mezerník", "Další stránka"),
        ("← / ↑ / PgUp / Backspace", "Předchozí stránka"),
        ("Home / End", "Začátek / konec knihy"),
        ("Kolečko myši, tažení", "Listovat"),
        ("Klik u levého / pravého okraje", "Listovat"),
        ("Klik do textu", "Označit větu, odkud číst nahlas (během čtení přeskočí na ni)"),
        ("Dvojklik na slovo", "Přeložit slovo a uložit do Slovníčku"),
        ("Pravé tlačítko na odstavci", "Přeložit, označit barvou, poznámka, číst nahlas, kopírovat"),
        ("Ctrl+F", "Hledat v celé knize"),
        ("F9", "Zobrazit nebo skrýt panel (obsah, hledání, označené)"),
        ("F11", "Celá obrazovka"),
        ("Esc", "Ukončit celou obrazovku"),
        ("F6", "Přepnout zpět na úpravy"),
    ]),
    ("Média – komiks", [
        ("Ctrl+B / Ctrl+I", "Označený text panelu tučně / kurzívou (v textu jako **…** a *…*)"),
        ("Náhled: táhnout bublinu myší", "Posunout bublinu nebo rámeček vypravěče"),
        ("Náhled: táhnout ⚪ na ocásku", "Natočit ocásek bubliny k postavě"),
        ("Náhled: pravé tlačítko", "Vrátit automatické umístění (bublina / celá stránka)"),
    ]),
    ("Nahrávací studio (vlastní hlas)", [
        ("Mezerník", "Nahrát větu / Stop a uložit"),
        ("← / →", "Předchozí / další věta"),
        ("Enter", "Přehrát nahranou větu"),
        ("+ / −", "Větší / menší písmo věty"),
        ("↑ / ↓", "Další / předchozí barva LED mikrofonu Maono pro to, co se právě děje"),
        ("Tlačítko mute na mikrofonu", "Ztlumit (LED zhasne); volitelně místo mezerníku – odtlumit = nahrávat, "
                                       "ztlumit = stop (Barvy…)"),
    ]),
    ("Média – střih filmu (✂ Hotový film)", [
        ("Tažení levým tlačítkem na časové ose", "Označit úsek"),
        ("Delete / Backspace", "Vystřihnout označený úsek, nebo smazat vybraný titulek / políčko / zvuk"),
        ("Pravé tlačítko na časové ose", "Vložit titulek, políčko s textem nebo obrázkem, zvuk, přechod, filtr, hlasitost"),
        ("Pravé tlačítko na obraze", "Vložit nebo upravit políčko v obraze"),
        ("Tažení políčka v obraze", "Posunout políčko, za roh změnit velikost"),
        ("Dvojklik na titulek / políčko / zvuk", "Upravit"),
        ("← / →", "Kurzor o sekundu"),
        ("Shift+← / Shift+→", "Kurzor o jeden snímek"),
        ("Ctrl+kolečko myši", "Přiblížit / oddálit časovou osu"),
        ("Ctrl+Z", "Vrátit poslední úpravu"),
        ("Esc", "Zrušit výběr"),
    ]),
]

ABOUT = """
<h2>Překladač knih a dokumentů</h2>
<p>Program pro Windows, který <b>překládá</b> knihy a dokumenty, pomáhá <b>napsat knihu</b>
s umělou inteligencí, knihy <b>upravuje</b> a <b>čte</b> jako e-čtečka – včetně čtení nahlas –
a dělá z nich <b>audioknihy, obrázkové filmy a komiksy</b>.
Klíče ke službám se ukládají šifrovaně (Windows DPAPI) a nikam se neposílají.</p>

<h3>🌍 Překlad</h3>
<ul>
<li>Přetáhněte do seznamu soubory (EPUB, MOBI, AZW3, KFX, PDF, DOCX, ODT, RTF, TXT, HTML, obrázky JPG/PNG…),
zvolte cílový jazyk, výstupní formát a překladač a klikněte na <b>▶ Spustit</b>.</li>
<li><b>📖 Glosář knihy</b> (karta Překladač): jména a pojmy přeložené v celé knize stejně.</li>
<li>Režim <b>Jen převést formát</b> změní formát bez překladu (např. PDF → DOCX, EPUB → MOBI).</li>
<li><b>Obrázky a skeny</b> se čtou pomocí OCR (Tesseract v počítači, nebo Gemini / Claude). Více obrázků
jde spojit do jednoho dokumentu, nebo uložit každý zvlášť (karta Obrázky a OCR).</li>
<li>Překladače: Google (zdarma), Google Cloud, DeepL, Microsoft Azure, Claude, Gemini, OpenAI-kompatibilní,
Ollama, llama.cpp a LibreTranslate (ve vlastním počítači) a offline překlad bez internetu. Klíče a návody jsou
v <b>⚙ Nastavení → Služby a klíče</b>.</li>
</ul>

<h3>✍️ Napsat knihu</h3>
<ul>
<li>Napište popis (asi 20 vět), zvolte žánr, styl a délku. AI navrhne osnovu, kterou můžete upravit,
a pak píše kapitolu po kapitole.</li>
<li>Hotovou knihu otevřete v <b>okně knihy</b>: úpravy textu jako ve Wordu, obrázky a obálka
(vlastní obrázek, nebo <b>🎨 Navrhnout obálku AI</b> – AI nakreslí obrázek a program na něj napíše název a autora; s volbou <i>Microsoft Copilot</i> se popis zkopíruje a Copilot otevře v prohlížeči, obrázek pak vrátíte tlačítkem 📋 Vložit ze schránky nebo 📂 Ze souboru…),
karty Hledání, Metadata (anotace, série, ISBN… se uloží do všech formátů) a Export (EPUB, PDF, Word, Kindle…), tisk.</li>
<li>Otevřít jde i hotovou knihu (DOCX, EPUB, PDF, MOBI…) – rozdělí se na kapitoly.</li>
<li><b>🧑‍🏫 Redaktor</b> (karta Rozsah a služba): druhý model zkontroluje každou napsanou kapitolu – opraví text,
nebo jen napíše připomínky. Např. píše Claude a opravuje Gemini. Tlačítko <b>Zkontrolovat kapitoly</b> na kartě Kniha
projde i hotovou knihu. Původní text kapitoly zůstává uložený. Výchozí je režim <b>Navrhnout opravy ke schválení</b>:
text se nemění, návrhy uvidíte v okně knihy (Kniha → <b>🧑‍🏫 Návrhy redaktora…</b>) oranžově podtržené a každý přijmete
nebo odmítnete.</li>
<li><b>📦 Vydat na Amazon KDP…</b> (karta Výstupní formáty) – vše pro tištěnou knihu na Amazonu:
<b>tiskové PDF</b> vnitřku (formát 6 × 9″ a další, širší okraj u hřbetu podle počtu stran, čísla stran,
tiráž), <b>obálka s hřbetem</b> (zadní strana + hřbet + přední strana se spadávkou, šířka hřbetu
z počtu stran, místo pro čárový kód), <b>popis pro Amazon</b> (AI navrhne podtitul, popis, 7 klíčových slov
a kategorie z osnovy – ne z celého textu) a <b>rozbor recenzí</b> podobných knih (vložíte recenze, AI shrne,
co čtenářům chybělo; návrhy jdou přidat do popisu knihy). Na KDP pak vyberete stejný formát a papír,
„No Bleed“ a nahrajete obě PDF.</li>
</ul>

<h3>📖 Čtečka</h3>
<ul>
<li>Stránky jako v e-čtečce (jedna nebo dvě), animace listování, obsah, záložky, hledání v knize,
označování 4 barvami s poznámkou, překlad odstavce a slova se Slovníčkem.</li>
<li><b>Čtení nahlas</b> – hlasy Windows, stažený český hlas Jirka (bez internetu), nebo přirozené
hlasy Azure a Google (s klíčem). Kliknutím do textu určíte, odkud číst.</li>
<li><b>Hledat knihy</b> – Project Gutenberg a Google Books přímo v programu, obchody a knihovny v prohlížeči.</li>
<li>Karta <b>Vzhled</b>: barvy Den / Sépie / Noc, písmo, řádkování, okraje, celá obrazovka (F11).</li>
</ul>

<h3>🎞 Média</h3>
<ul>
<li><b>🎧 Audiokniha</b> – jedna stránka s pásem karet jako Word: <b>🎙 Namluvit</b>, <b>👥 Postavy</b>
a <b>💾 MP3</b> namluví knihu otevřenou v okně knihy po kapitolách (vypravěč a postavy různými hlasy,
kvalita, MP3; namlouvání jde kdykoli zastavit tlačítkem ■ Zastavit vpravo nahoře); <b>🎧 Hotová</b>,
<b>🔉 Zvuky</b> (zvuky na pozadí), <b>📝 Popis</b> (název, autor, obálka) a <b>📤 Uložit jako</b> ji pak upraví.
Vpravo nahoře je vždy 📂 Otevřít knihu… a pod ním 🎧 Namluvit. Hotovou audioknihu jde otevřít a upravit: pořadí a názvy kapitol, odebrání,
obálka, namluvit kapitolu znovu, zvuky na pozadí (AI navrhne místa) a uložit jako jiný formát
(MP3, M4B s kapitolami…). Audioknihu bez textu umí program přepsat zpět na text.</li>
<li><b>🎬 Obrázkový film</b> – z knihy se navrhnou scény, ke každé AI napíše popis obrázku
(<b>🤖 Napsat popisy</b> přeskočí scény, které už obrázek nebo popis mají; když Gemini nebo jiná služba
narazí na limit, popisy dopíše Ollama v počítači) a obrázky se nakreslí – Stable Diffusion nebo FLUX
ve vašem počítači, případně Gemini. Styl a <b>prostředí příběhu</b> drží obrázky jednotné. Film jde
udělat i z vlastních fotek; k obrazu se přidá namluvená audiokniha.</li>
<li><b>✂ Hotový film</b> – střih na časové ose: tažením myší označíte úsek a <b>Delete</b> ho vystřihne.
<b>Pravým tlačítkem</b> vložíte titulky, políčko s textem nebo obrázkem do obrazu (myší ho posunete
a zvětšíte), zvuky, přechod do další kapitoly, filtr a hlasitost. Tlačítko <b>⤢ Celý film</b> nabídne
hudbu na pozadí, ztlumení hudby při řeči, plynulý začátek a konec a jazykové stopy. Úpravy jde vracet
(<b>↶ Zpět</b>, Ctrl+Z), osu přibližovat a výsledek si prohlédnout v <b>▶ Náhled úprav</b>. Uložit jde
jako jeden soubor s kapitolami, s titulky v obraze, v jiném rozlišení…</li>
<li><b>💬 Komiks</b> – AI napíše scénář kapitoly (panely, vypravěč v rámečku, repliky v bublinách),
nebo text rozdělí program sám bez AI. Obrázky panelů se nakreslí stejně jako u filmu nebo se vloží
vlastní fotky. Uložit jako PDF, CBZ nebo obrázky; z komiksu jde udělat i film.</li>
<li>Komiks: <b>počet okýnek</b> v kapitole „podle textu“ nebo pevné číslo (např. 20); text panelu
<b>tučně</b> a <i>kurzívou</i> (Ctrl+B / Ctrl+I) a velikost písma panelu (Malé – Obří, „Všem panelům“).
Obrázkový film: <b>počet scén</b> v kapitole „podle textu“ nebo pevné číslo.</li>
<li><b>👤 Postavy</b> (karta v komiksu i obrázkovém filmu): pevný vzhled postav – napíšete ho sami (i česky),
<b>📖 Z osnovy</b> ho bez AI vezme z osnovy knihy a vícehlasé audioknihy, jinak ho AI určí na začátku prvního
scénáře nebo popisů obrázků (tlačítko 🤖 Z knihy kdykoli). Jedna postava na řádek: <i>Jméno: postava | obvyklé
oblečení</i> (anglicky). V popisu obrázku pak stačí <b>[Jméno]</b> a pohyb (ruce, nohy, postoj, výraz);
<b>[Jméno: hooded cloak]</b> = v této scéně jiné oblečení. Před kreslením se vloží vždy stejný vzhled. <b>Pro koho:</b> pro všechny (bez nahoty), nebo pro dospělé (dospělé postavy smí být podle scény i svlečené; děti a mladiství vždy oblečení).</li>
<li><b>🏠 Místa</b> (karta vedle 👤 Postavy): místa, kde se děj opakuje – AI je určí spolu se vzhledem postav.
V popisu obrázku <b>{Místo}</b> nebo <b>{Místo: pohled od dveří, večer}</b>. Tlačítko <b>➕ Přidat místo</b> doplní hotová místa – byt, kancelář, restaurace, park, kavárna, ulice, les… (popis jde dál upravit). <b>Místnosti</b>: „🏢 Místo s místnostmi“ (byt, dům, restaurace, kancelář, škola, nemocnice, kino) nebo „🚪 Přidat místnost k…“ (k jakémukoli místu) přidá např. <b>Byt – koupelna</b>, <b>Restaurace – bar</b>, <b>Dům – garáž</b>, <b>Dům – chodba</b> (i vlastní místnost). Místnost dostane při kreslení i popis bytu nebo domu, ke kterému patří – všechny místnosti spolu ladí. V popisu obrázku <b>{Byt – koupelna}</b>, a je-li v knize jen jedna koupelna, stačí <b>{Koupelna}</b>.
<b>🗂 Strom míst…</b> ukáže místa a jejich místnosti přehledně (Byt ▸ Koupelna, Dům ▸ Koupelna): místnost přetáhněte myší k jinému bytu či domu, dvojklikem upravíte popis, pravým tlačítkem přejmenujete, přesunete nebo odeberete (popisy obrázků se samy upraví). <b>Místo přetáhněte na panel / scénu</b> v seznamu nebo do popisu obrázku – vloží se přesný název ({Dům – Koupelna}), takže dvě koupelny se nespletou. Když v popisu zůstane nejasné {Koupelna}, kreslení na to v záznamu upozorní.</li>
<li><b>📍 Místo obrázku</b> – vpravo nad popisem obrázku vyberete, kde se panel / scéna odehrává (Byt › Koupelna, Dům › Koupelna). Panely bez vlastního místa převezmou místo předchozího (scéna pokračuje). 🤖 Scénář pomocí AI místa určí sám, u hotových scénářů je doplní <b>📍 Doplnit místa</b> na kartě 🏠 Místa (ručně vybraná místa nepřepíše) a když kapitola místa nemá vůbec, určí je kreslení samo před psaním popisů.</li>
<li><b>⏩ Tempo</b> (karta v Komiksu i Obrázkovém filmu): <b>vypnuto</b> = jako dosud (podrobně). <b>Svižné / rychlé</b> = méně panelů a scén a každý obrázek ukáže nový okamžik, který posouvá děj – AI neopakuje předchozí panel ani stejný záběr. Platí pro nový scénář od AI, nové popisy obrázků a ↺ Navrhnout znovu.</li>
<li><b>📝 Zkrácený film</b> (Obrázkový film → ⏩ Tempo): vypravěč nečte celou kapitolu, ale zkrácené převyprávění od AI (na polovinu, třetinu nebo pětinu) – <b>🤖 Zkrátit text</b>, nebo se chybějící kapitoly zkrátí samy při 🎬 Vytvořit. Text jde <b>✏ upravit</b>. Vypnutím se vrátí celý film; scény obou verzí se ukládají zvlášť.</li>
<li><b>🖼 Karty postav a míst…</b>: postava se nakreslí jednou (zepředu, z boku, zezadu), místo jednou (prázdné).
Kartu jde nakreslit znovu, <b>✏ upravit</b> slovy (jiné oblečení…), <b>💾 uložit</b> jako obrázek, nebo vložit
vlastní ze souboru; <b>📝 Popis z obrázku</b> z karty napíše popis postavy nebo místa (Gemini, Claude, Ollama
s modelem pro obrázky). Obrázky se pak kreslí podle karet – postava i místnost zůstanou stejné, mění se postoj a úhel
pohledu. Umí <b>Gemini</b>, <b>FLUX.2 klein 4B</b> (🧩 Model…; v počítači zdarma, rychlý, licence Apache 2.0 –
i komerčně) a <b>FLUX.1 Kontext</b> (🧩 Model…; pomalejší, licence jen pro nekomerční použití); ostatní modely
karty přeskočí.</li>
<li><b>Pravé tlačítko na panelu / scéně:</b> 💾 Uložit obrázek (u komiksu i panel s bublinami),
🗑 Odebrat obrázek (jen z tohoto panelu), 🗑 Smazat obrázek z knihy (zmizí ze všech panelů, scén i z nabídky).
V <b>👁 Náhledu</b> komiksu jde bubliny přetáhnout myší a ocásek natočit k postavě (⚪ na konci ocásku).</li>
<li><b>Kreslení víc kapitol najednou</b> (karta 🖌 Kreslení AI): 🖌 Nakreslit chybějící, 🤖 Napsat popisy
a scénář nabídnou tlačítko <b>Kapitoly od–do</b> nebo <b>Jen tato kapitola</b>; hotové se přeskočí, po zastavení
stačí spustit znovu. Se zaškrtnutým <b>Pak rovnou kreslit</b> se po scénáři / popisech od AI samo kreslí.
Během kreslení jde listovat v kapitolách.</li>
<li><b>Na čem kreslit</b> (grafická karta / jen procesor / Gemini) je jedna volba pro komiks, film
i Nastavení. Přepnutí platí hned, i během kreslení. Karta 🌍 <b>Prostředí</b> drží postavy a místa
na všech obrázcích stejné.</li>
<li>Kreslení a Ollama (AI v počítači) se o grafickou kartu střídají – nikdy neběží naráz.
Doba obrázku na grafice s 8 GB: sd-turbo asi 5–15 s, FLUX asi 1–2 minuty; přesný čas je v záznamu
(„✓ nakresleno za … s“).</li>
</ul>

<h3>🎙 Vlastní hlas – nahrávací studio</h3>
<ul>
<li><b>⚙ Nastavení → Součásti → 🎙 Nahrávací studio…</b>: program ukazuje věty a vy je načtete
(asi 300 a více vět). Klávesy: <b>mezerník</b> nahrát / stop, <b>← →</b> předchozí / další věta,
<b>Enter</b> přehrát, <b>+ −</b> písmo (nebo posuvník). Kontrola kvality ukáže hlasitost, ticho a výšku hlasu.</li>
<li>Seznam hlasů nahoře: nový hlas = napsat nové jméno, <b>🗑</b> hlas odstraní (nahrávky do koše).</li>
<li><b>💡 LED mikrofonu</b> (Maono PD200X): barva podle toho, co se děje (výchozí: nenahrávám zhasnuto,
nahrávám červená, přehrávám zelená), <b>Barvy…</b> a šipky ↑ ↓ ji mění. Tlačítko <b>mute</b> na mikrofonu
program pozná (LED zhasne, „🔇 ZTLUMENO“) a v Barvy… může nahrávání ovládat místo mezerníku.</li>
<li>Natrénovat hlas jde v <b>🖥 tomto počítači</b> (grafika NVIDIA přes WSL) nebo zdarma v Google Colab;
hotový hlas (.onnx) se importuje a pak čte knihy a namlouvá audioknihy bez internetu.</li>
</ul>

<h3>⚙️ Nastavení</h3>
<ul>
<li><b>Služby a klíče</b> – klíče k překladačům a hlasům, tlačítka 📘 Návod a ✔ Otestovat.</li>
<li><b>Součásti</b> – Calibre (volitelně pro AZW3/KFX), Tesseract a jazyky OCR, offline překlad,
<b>Stable Diffusion</b> (grafická karta / procesor, model sd-turbo, FLUX nebo vlastní, úsporný FLUX
pro počítače s méně pamětí, ✔ Otestovat ukáže, na čem kreslí a jak rychle) a vlastní hlas (nahrávací studio,
trénink, import hlasu Piper).</li>
<li><b>Obecné</b> – výstupní složka, automatické ukládání, čtečka, jazyk programu, kontrola nových verzí
a <b>záloha nastavení</b> pro nový počítač.</li>
<li><b>☁ Knihy a čtení i v telefonu</b>: v Služby a klíče se přihlásíte ke Google Disku nebo Synology
(nastavení jde přenést do telefonu QR kódem); knihy na Disku a pokračování ve čtení jsou v 📖 Čtečka → Moje knihy.</li>
<li><b>Info</b> – verze, co program umí, historie verzí a vlastní poznámky.</li>
<li><b>Vzhled</b> – skiny (vlastní vzhled programu, jdou doinstalovat jako soubor .skin).</li>
</ul>

<h3>📜 Licence a odpovědnost za obsah</h3>
<ul>
<li>Program je zdarma a poskytuje se „tak, jak je“, bez záruky. Celé podmínky jsou v souboru
<b>LICENCE.txt</b> ve složce programu (potvrzují se při instalaci); licence přibalených programů v THIRD_PARTY.txt.</li>
<li><b>Za obsah odpovídá jeho autor</b> – vy: co programem vytvoříte a komu ho zpřístupníte, i s právními
důsledky. Autor programu obsah nevidí ani nešíří. Online služby (Claude, Gemini, DeepL…) mají vlastní podmínky
a filtry; programy v počítači (Stable Diffusion, Ollama) žádné.</li>
<li><b>Obrázky „Pro dospělé“</b> (karta 👤 Postavy) se zapnou až po souhlasu: dospělé postavy smí být podle děje
i svlečené, sexuálně explicitní obrázky program nevytváří, obsah pro dospělé nepatří dětem (§ 191 TZ).
<b>Děti a mladiství jsou vždy oblečení</b> – pornografie s dítětem nebo osobou, která se jako dítě jeví, je
trestná i jako kresba nebo obrázek od AI (§ 192 TZ).</li>
<li>Skutečné osoby (podoba, jméno, hlas) jen s jejich souhlasem; překlad, audiokniha, komiks či film z cizí knihy
potřebuje ke zveřejnění svolení držitele práv; obsah od AI je dobré při zveřejnění označit (AI Act).
Při pochybnostech se poraďte s právníkem.</li>
<li><b>Licence modelů</b> (stahují se zvlášť, každý uživatel přijímá licenci sám): <b>FLUX.1 schnell</b>,
<b>Z-Image-Turbo</b> a <b>FLUX.2 klein 4B</b> – zdarma i komerčně (Apache 2.0); <b>SD-Turbo</b> – komerčně do obratu 1 mil. USD s registrací u Stability AI;
<b>Gemini</b> – podle podmínek Google (práva k obrázkům si nenárokuje; před prodejem ověřit); <b>FLUX.1 Kontext</b> – jen nekomerčně (osobní potřeba,
koníček); obrázky sice smíte použít i komerčně, ale kreslit jím obsah na prodej je šedá zóna – na prodej
raději FLUX.2 klein 4B (také kreslí podle karet), Z-Image-Turbo, schnell, SD-Turbo, Gemini, nebo komerční licence
u Black Forest Labs.</li>
<li><b>Prodej programu</b> licence modelů neomezují (modely nejsou jeho součástí); nesmí se ale přibalit
a je třeba dodržet licence přibalených součástí (THIRD_PARTY.txt). Podrobně LICENCE.txt, body 7 a 8.</li>
</ul>

<h3>💡 Tipy</h3>
<ul>
<li>Na celé knihy je nejspolehlivější Google Cloud, DeepL Free nebo Gemini; Google zdarma může při velkém
množství textu dočasně omezit přístup – program pak počká a pokračuje.</li>
<li>Nová verze: program se po spuštění sám podívá na GitHub a nahoře v okně ukáže upozornění
(Aktualizovat teď / Přeskočit); stažená verze se nainstaluje po zavření programu. Ručně:
Nastavení → Obecné → <i>Zkontrolovat novou verzi</i>.</li>
<li>Levý panel: <b>🎞 Média</b> se rozbalí na Audiokniha, Obrázkový film, Hotový film a Komiks;
každá část má nahoře pás karet jako Word.</li>
</ul>
"""


def shortcuts_html(filter_text: str = "") -> str:
    """Zkratky jako HTML tabulka (s filtrem podle textu)."""
    import html

    f = filter_text.strip().lower()
    out = []
    for area, items in SHORTCUTS:
        rows = [(k, d) for k, d in items if not f or f in k.lower() or f in d.lower() or f in area.lower()]
        if not rows:
            continue
        out.append(f"<h3>{html.escape(area)}</h3><table cellspacing='0' cellpadding='4' width='100%'>")
        for k, d in rows:
            out.append(f"<tr><td width='34%'><b><code>{html.escape(k)}</code></b></td><td>{html.escape(d)}</td></tr>")
        out.append("</table>")
    return "".join(out) or "<p>Nic nenalezeno.</p>"
