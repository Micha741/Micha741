// Nápověda a historie verzí aplikace pro Android (Nastavení → Info).
// Při každé změně se přidá řádek k nejnovější verzi; nová verze = zvýšit "version" v app.json a přidat ji sem nahoru.
// Pozor: změna "version" mění otisk (runtimeVersion) → aktualizace bez APK (eas update) se do nainstalovaných APK nedostane.
// Změny posílané aktualizací bez APK proto patří k verzi nainstalovaného APK (s „🔄 Aktualizace bez APK:“).

export interface Release {
  version: string;
  /** datum vydání; prázdné = připravuje se */
  date: string;
  items: string[];
}

export const ANDROID_HISTORY: Release[] = [
  {
    version: '1.2.1',
    date: '27. 12. 2026',
    items: [
      '🔄 Aktualizace bez APK: klíče Gemini, OpenRouter a DeepL – návod k vložení a kontrola počtu znaků (upozorní, když znak chybí nebo přebývá); mezery a zalomení řádku z kopírování se odstraní samy.',
      '🔄 Aktualizace bez APK: Gemini jako ve Windows – 🌐 Získat klíč (AI Studio) a 📋 Vybrat model… (modely, které váš klíč smí, od nejlepšího pro překlad, s popisem).',
      '🔄 Aktualizace bez APK: 🔑 OpenRouter jako ve Windows: Nastavení → Služby a klíče → 🔑 Přihlásit k OpenRouteru – přihlásíte se v prohlížeči a klíč se doplní sám; 📋 Načíst modely zdarma nabídne modely zdarma (nahoře ten, který sám vybere dostupný).',
      '🎙 Vlastní hlas Piper ve čtečce, bez internetu: 🗣 → ☁ Z Disku / Synology (hlas poslaný z Windows tlačítkem „📱 Poslat hlas do telefonu“) nebo 📁 Ze souborů (.onnx a .onnx.json). Další věta se připravuje, zatímco hraje aktuální.',
      '🔄 Aktualizace bez instalace APK: opravy a novinky se stáhnou samy po spuštění aplikace, nahoře se nabídne Restartovat; ruční kontrola v Nastavení → Info.',
      'Gemini: když je zvolený model přetížený (HTTP 503), překlad zkusí jiné dostupné modely (nejlepší první, Gemma nakonec) a pokračuje.',
      'Adresy (Synology/WebDAV, OpenRouter…) bez psaní http:// a https:// – doplní se samy (v domácí síti http, jinak https).',
      '📷 Načíst z počítače: nastavení synchronizace (Google Disk i s přihlášením, Synology) se přenese QR kódem z Windows – vyfoťte ho v Nastavení, nebo naskenujte fotoaparátem telefonu.',
      'ID klienta Google: stačí část před tečkou, konec „.apps.googleusercontent.com“ se doplní; u ID i tajného klíče kontrola počtu znaků (upozorní, když znak chybí nebo přebývá).',
    ],
  },
  {
    version: '1.2.0',
    date: '22. 11. 2026',
    items: [
      'Obrázky v knize: velikost (malý až celá stránka), otočení, oříznutí (obálka 2:3, čtverec, 16:9…), použít jako obálku, odebrat.',
      'Více obrázků najednou v pořadí výběru; první se nabídne jako obálka. Obálka: oříznout na 2:3, nebo celý obrázek.',
      'Obálka s názvem nebo „jen název“: s obálkou už není navíc titulní strana (název je v metadatech), bez obálky jen název – jako ve Windows.',
      'Karta Metadata: podtitul, anotace, žánr, série a díl, vydavatel, datum, ISBN, práva – uloží se do EPUB, Kindle, Wordu a projektu a načtou se zpět.',
      'Ochrana knihy: vodoznak „Licence pro: …“ do každé kapitoly (karta Uložit).',
      'Hledat knihy: Wikizdroje (kniha se sestaví z kapitol v pořadí obsahu) a Open Library / Internet Archive přímo v aplikaci, zaškrtávátka zdrojů s počtem výsledků, štítek „otevře Překladač“ / DRM.',
      'Čtečka: 🔊 Číst odsud (podržte prst na odstavci), dvě stránky vedle sebe na šířku, celá obrazovka bez horní lišty.',
      'Nastavení → Info: nápověda a historie verzí.',
      'Oprava: uložení PDF v telefonu počká, až je soubor hotový.',
      '☁ Synchronizace s Windows přes Google Disk: místo čtení, záložky, označené s poznámkami a knihy – začnete číst v počítači a pokračujete v telefonu (a obráceně).',
      '📷 Text z fotky (Překlad → Soubor → Z fotky): vyfotit stránku nebo vybrat víc fotek stránek – text se přečte v telefonu bez internetu (Google ML Kit), případně přes Gemini/Claude, a jde hned přeložit, uložit nebo číst. Když přečíst nejde (bez internetu a klíče), fotky zůstanou uložené a přečtou se později.',
      '🗄 Synchronizace i přes vlastní Synology NAS / WebDAV (Nextcloud…) místo Google Disku; v domácí síti funguje i adresa http://.',
    ],
  },
  {
    version: '1.1.0',
    date: '12. 11. 2026',
    items: [
      'Čtení nahlas s pozastavením, rychlostí a výběrem hlasu.',
      '☰ nabídka ve čtečce: kapitoly, hledání v celé knize, označené odstavce.',
      'Zvýraznění 4 barvami s poznámkami, slovníček přeložených slov, animace listování.',
      'Výsledky z katalogu Google Books a našeptávač při hledání; PDF s heslem nebo chráněná proti tisku.',
    ],
  },
  {
    version: '1.0.0',
    date: '10. 11. 2026',
    items: [
      'Převod a překlad knih v telefonu: EPUB, PDF, DOCX, TXT, MOBI, PDB a projekty z Překladače na počítači.',
      'Offline překlad v telefonu (Google ML Kit), Google, DeepL, Claude, Gemini a další.',
      'Čtečka s knihovnou, záložkami a překladem odstavce i slova; hledání knih na Project Gutenberg; skiny.',
    ],
  },
];

export const ANDROID_HELP: { title: string; text: string }[] = [
  { title: 'Čtečka', text: 'Klepnutí vlevo/vpravo = listovat, uprostřed = nabídka. Tažení prstem otáčí stránky. Dvojité klepnutí na slovo ho přeloží a uloží do slovníčku. Podržení prstu na odstavci: překlad, označení barvou, poznámka a 🔊 Číst odsud.' },
  { title: 'Čtení nahlas', text: '🔊 v nabídce čtečky čte od první věty na stránce; dole jde pozastavit, zrychlit/zpomalit a vybrat hlas (🗣). Český hlas doinstalujete v Nastavení telefonu → Převod textu na řeč.' },
  { title: 'Překlad a převod', text: 'Karta Soubor → Otevřít, na kartě Překlad zvolte jazyk a překladač, na kartě Uložit formát a případně vodoznak. Tlačítko ▶ vpravo přeloží nebo převede knihu.' },
  { title: 'Text z fotky', text: 'Překlad → Soubor → 📷 Z fotky: vyfoťte stránku (rovně, celou, při dobrém světle) nebo vyberte víc fotek stránek najednou. Text se přečte přímo v telefonu bez internetu; když se to nepovede, použije se Gemini nebo Claude (s klíčem). Pak knihu přeložíte nebo uložíte jako ostatní.' },
  { title: 'Obrázky a obálka', text: 'Karta Obrázky: obálka (oříznout 2:3 nebo celá), obálka s názvem, jen název, vložení více obrázků a Upravit… (velikost, celá stránka, otočit, oříznout, obálka, odebrat).' },
  { title: 'Metadata', text: 'Karta Metadata → Upravit…: anotace, série a díl, ISBN… – uloží se do EPUB, Kindle, Wordu a projektu pro počítač.' },
  { title: 'Hledat knihy', text: 'Zaškrtněte zdroje (Wikizdroje, Open Library, Google Books, Project Gutenberg). U knihy je vidět, jestli ji Překladač otevře, nebo je zašifrovaná (DRM). Obchody a knihovny se otevřou v prohlížeči.' },
  { title: 'Google Disk (synchronizace s Windows)', text: 'Nastavení → Služby a klíče → Google Disk: stejné ID klienta a tajný klíč jako ve Windows, pak Přihlásit (kód se zadá na google.com/device). Knihovna se pak synchronizuje sama: místo čtení, záložky a označené; knihy z počítače se objeví nahoře v Číst → ☁ Google Disk.' },
  { title: 'Synology / WebDAV', text: 'Nastavení → Služby a klíče → Synchronizace → Synology / WebDAV: adresa (doma http://192.168.x.x:5005/sdílená-složka, z internetu https://…synology.me:5006/…), uživatel a heslo jako ve Windows → Otestovat. V DSM musí běžet balíček WebDAV Server.' },
  { title: 'Vlastní hlas', text: 'Ve Windows: Nastavení → Součásti → Vlastní hlas → 📱 Poslat hlas do telefonu. V telefonu při čtení nahlas 🗣 → ☁ Z Disku / Synology a klepněte na hlas (asi 60 MB, nejlépe přes Wi-Fi). Pak čte bez internetu. Podržením prstu na hlasu ho odeberete.' },
  { title: 'Aktualizace', text: 'Nové verze přicházejí samy: po spuštění se stáhnou na pozadí a nahoře se objeví 🔄 Restartovat. Ručně: Nastavení → Info → Zkontrolovat aktualizaci. Nové součásti telefonu (např. vlastní hlas) potřebují jednou nové APK.' },
  { title: 'Gemini', text: 'Nastavení → Služby a klíče → Google Gemini → 🌐 Získat klíč: přihlaste se účtem Google, Create API key, zkopírujte (📋) a vložte do pole API klíč (podržte prst → Vložit). Klíč začíná AIza a má 39 znaků. Pak 📋 Vybrat model…' },
  { title: 'OpenRouter', text: 'Nastavení → Služby a klíče → 🔑 Přihlásit k OpenRouteru: v prohlížeči se přihlaste a klepněte na Authorize – aplikace se vrátí a klíč uloží sama. 📋 Načíst modely zdarma → klepněte na model. Pak v Překladu zvolte OpenRouter.' },
  { title: 'Klíče', text: 'Klíče ke službám se ukládají zašifrovaně jen v telefonu (Android Keystore) a nikam se neposílají.' },
];
