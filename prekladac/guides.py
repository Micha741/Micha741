"""Návody, jak získat klíče ke službám (zobrazují se v Nastavení tlačítkem „Návod“)."""

GUIDES = {
    "google": """Google Překladač – bez klíče

Nic se nenastavuje. Stačí v hlavním okně zvolit překladač „Google Překladač“.

Pozor: jde o neoficiální bezplatný přístup bez zveřejněných limitů. Při překladu
velkého množství textu (celá kniha) může Google přístup na čas omezit (HTTP 429).
Program proto posílá text po jednom kousku s pauzami, při omezení počká (až
několik minut) a pak pokračuje – celá kniha se tak překládá pomaleji.
Na celé knihy je spolehlivější Google Cloud Translation, DeepL Free nebo Gemini.

KDYŽ TO NEJDE
  „HTTP 429“ / překlad se na dlouho zastaví – Google omezil přístup; program počká a pokračuje.
    U celé knihy přejděte na Google Cloud Translation (stejná kvalita, bez omezení).
  „Chyba připojení / certifikátu“ – antivirus nebo firemní síť blokuje Google; zkuste jinou síť
    nebo vypnout kontrolu HTTPS v antiviru.
ODKAZY
  Vyzkoušet v prohlížeči: https://translate.google.com""",

    "google_cloud": """Google Cloud Translation – oficiální služba, zdarma 500 000 znaků měsíčně

Kvalita je stejná jako u bezplatného Google Překladače, ale se zveřejněnými limity,
takže velké knihy se přeloží rychle a bez omezení (HTTP 429).
Cena: prvních 500 000 znaků každý měsíc zdarma, pak zhruba 20 USD za milion znaků.

1. Otevřete https://console.cloud.google.com a přihlaste se účtem Google.
2. Vytvořte projekt (nahoře „Select a project“ → „New project“).
3. Billing (Fakturace): propojte projekt s fakturačním účtem a platební kartou.
   Google to vyžaduje i pro bezplatnou část; v rámci 500 000 znaků nic neplatíte.
4. APIs & Services → Library → vyhledejte „Cloud Translation API“ → Enable (Povolit).
5. APIs & Services → Credentials → Create credentials → API key. Klíč zkopírujte.
6. Doporučeno: u klíče zvolte „Restrict key“ → API restrictions → jen
   „Cloud Translation API“ (klíč pak nejde zneužít pro jiné služby).
7. Klíč vložte sem a klikněte na Otestovat. Ukládá se zašifrovaně (Windows DPAPI).

Hlídání útraty: Billing → Budgets & alerts → nastavte rozpočet třeba 1 USD,
Google vás upozorní e-mailem dřív, než by se něco platilo.

KDYŽ TO NEJDE
  „HTTP 403 … API has not been used / is disabled“ – Cloud Translation API není v projektu povolené
    (krok 4), nebo je klíč z jiného projektu. Po povolení počkejte pár minut.
  „HTTP 403 … billing“ – projekt není propojený s fakturací (krok 3).
  „HTTP 400 API key not valid“ – klíč je zkopírovaný neúplně nebo s mezerou.
  „HTTP 403 … API_KEY_SERVICE_BLOCKED“ – u klíče je omezení bez Cloud Translation API (krok 6).
ODKAZY
  Konzole: https://console.cloud.google.com
  Povolit API: https://console.cloud.google.com/apis/library/translate.googleapis.com
  Klíče: https://console.cloud.google.com/apis/credentials
  Ceník: https://cloud.google.com/translate/pricing""",

    "deepl": """DeepL API Free – zdarma 500 000 znaků měsíčně (zhruba 1 kniha)

1. Otevřete https://www.deepl.com/pro-api a zvolte plán „DeepL API Free“
   (ne „DeepL Pro“ pro běžné překládání).
2. Zaregistrujte se. DeepL ověřuje platební kartu, u plánu Free nic nestrhává.
3. Po přihlášení otevřete Účet → API Keys (https://www.deepl.com/your-account/keys).
4. Zkopírujte klíč – u bezplatného plánu končí na „:fx“.
5. Vložte ho sem do pole „API klíč“, klikněte na Uložit a pak na Otestovat.

Na konci překladu program vypíše, kolik z měsíčního limitu je využito.

KDYŽ TO NEJDE
  „HTTP 403“ – špatný nebo neúplně zkopírovaný klíč (klíč plánu Free končí na „:fx“).
  „HTTP 456 / vyčerpán měsíční limit“ – 500 000 znaků za měsíc je pryč; limit se obnoví v den
    založení účtu. Zbytek knihy přeložte jiným překladačem.
  „HTTP 429“ – moc požadavků najednou; program počká a zkusí znovu.
ODKAZY
  Registrace: https://www.deepl.com/pro-api
  Klíče: https://www.deepl.com/your-account/keys
  Využití limitu: https://www.deepl.com/your-account/usage""",

    "microsoft": """Microsoft Azure Translator – zdarma 2 miliony znaků měsíčně (úroveň F0)

1. Účet Azure: https://azure.microsoft.com/free (Microsoft účet, ověření telefonem a kartou;
   za úroveň F0 se neplatí).
2. Otevřete https://portal.azure.com, nahoře vyhledejte „Translator“ a klikněte na „+ Vytvořit“.
3. Vyplňte: Předplatné, Skupina prostředků („Vytvořit novou“, např. prekladac),
   Oblast (např. West Europe), Název (libovolný jedinečný),
   Cenová úroveň: F0 (Free) – zkontrolujte, že ne S1.
4. „Zkontrolovat a vytvořit“ → „Vytvořit“ → „Přejít k prostředku“.
5. V levém menu otevřete „Klíče a koncový bod“ a sem zkopírujte:
   • KLÍČ 1 → pole „KLÍČ 1“ (pozor, ať je to opravdu klíč této služby Translator),
   • Umístění/oblast (např. westeurope) → pole „Umístění/oblast“
     (u oblasti Global nechte pole prázdné),
   • Překlad dokumentu (https://…cognitiveservices.azure.com/) → pole „Překlad dokumentu – adresa“
     – jen pokud chcete překládat celé dokumenty se zachováním vzhledu.
6. Uložit → Otestovat.

Chyba 401 = špatný klíč nebo oblast. Nová služba se může aktivovat až několik minut.

KDYŽ TO NEJDE
  „HTTP 401“ – klíč nepatří ke službě Translator (např. je to klíč služby Speech), nebo nesedí oblast.
    Oblast pište jako v portálu malými písmeny bez mezer (westeurope); u Global nechte prázdné.
  „HTTP 403 … quota“ – vyčerpané 2 miliony znaků měsíčně úrovně F0; obnoví se příští měsíc.
  „HTTP 429“ – F0 má limit znaků za minutu; program počká a pokračuje.
  Překlad dokumentu hlásí chybu – potřebuje placenou úroveň S1 a vyplněnou adresu „Překlad dokumentu“.
ODKAZY
  Účet: https://azure.microsoft.com/free
  Portál: https://portal.azure.com
  Ceník: https://azure.microsoft.com/pricing/details/cognitive-services/translator/""",

    "gemini": """Google Gemini – bezplatná úroveň s limity

1. Otevřete https://aistudio.google.com a přihlaste se Google účtem.
2. Klikněte na „Get API key“ → „Create API key“.
3. Zkopírujte klíč (začíná „AIza…“) a vložte ho sem do pole „API klíč“.
4. Model: tlačítko 📋 Vybrat model… ukáže modely, které váš klíč smí používat (nejnovější nahoře).
   Flash – rychlý, dobrý překlad, bezplatná úroveň; Flash-Lite – nejrychlejší; Pro – nejlepší kvalita, ale
   bez zapnuté fakturace má jen malý nebo žádný bezplatný limit; „náhled (preview)“ se může změnit nebo zmizet.
   Placené použití: AI Studio → Billing (Fakturace) → propojit s Google Cloud a platební kartou.
5. Uložit → Otestovat.

Bezplatná úroveň má limit požadavků za minutu – program při překročení počká a zkusí to znovu.
Text z bezplatné úrovně může Google použít ke zlepšování služeb (na citlivé dokumenty ji nepoužívejte).
Pokud program hlásí „model nenalezen (404)“, zadejte do pole Model aktuální název z AI Studia.

KDYŽ TO NEJDE
  „HTTP 429 / RESOURCE_EXHAUSTED“ – překročený limit bezplatné úrovně (za minutu nebo za den);
    program počká. Denní limit se obnoví o půlnoci tichomořského času (u nás ráno).
  „User location is not supported“ (HTTP 400) – bezplatné Gemini API ve vaší zemi nejde; zapněte
    v AI Studiu fakturaci, nebo použijte jiný překladač.
  „API key not valid“ (HTTP 400/403) – klíč zkopírovaný neúplně, nebo smazaný v AI Studiu.
  „HTTP 429 … limit: 0“ u modelu Pro – model nemá na bezplatné úrovni žádný limit; zvolte Flash, nebo
    zapněte fakturaci.
ODKAZY
  Klíč: https://aistudio.google.com/apikey
  Limity: https://ai.google.dev/gemini-api/docs/rate-limits
  Ceník: https://ai.google.dev/gemini-api/docs/pricing
  Fakturace: https://aistudio.google.com/billing""",

    "claude": """Claude API (Anthropic) – placené podle spotřeby, nejlepší kvalita

1. Otevřete https://platform.claude.com a zaregistrujte se.
   (Předplatné Claude Pro/Max z claude.ai se na API nevztahuje.)
2. Nastavení → Billing: dobijte kredit (stačí 5–10 USD).
   Doporučeno: v části Limits nastavte měsíční limit útraty.
3. Nastavení → API Keys → Create Key. Klíč (začíná „sk-ant-“) se zobrazí jen jednou – hned ho zkopírujte.
4. Vložte ho sem do pole „API klíč“, vyberte model, Uložit → Otestovat.

Orientační cena za knihu ~300 stran: Opus 5.5 cca 5–10 USD, Sonnet 5.5 cca 2–5 USD, Haiku 5.5 pod 0,50 USD.
Program před překladem vypíše odhad a na konci skutečnou cenu.

KDYŽ TO NEJDE
  „HTTP 401“ – klíč je špatně zkopírovaný nebo smazaný (API Keys).
  „credit balance is too low“ – dobijte kredit (Billing).
  „HTTP 429“ – limit požadavků vaší úrovně účtu; program počká. Úroveň roste s útratou.
  „HTTP 529 / overloaded“ – služba je dočasně přetížená; program to zkusí znovu.
ODKAZY
  Konzole: https://platform.claude.com
  Ceník: https://www.anthropic.com/pricing
  Stav služby: https://status.anthropic.com""",

    "ollama": """Ollama – AI model ve vašem počítači (zdarma, offline)

NEJDŘÍV: zvládne to váš počítač?
  Model gemma3:12b má ke stažení asi 8 GB a potřebuje zhruba 12–16 GB paměti (ideálně grafickou kartu
  s 12 GB a více). S grafickou kartou 8 GB (např. RTX 3050/3060/4060) je nejlepší aya-expanse:8b
  (asi 5 GB, dělaný pro mnoho jazyků včetně češtiny) – vejde se celý do grafické karty. Na běžném
  notebooku použijte menší gemma3:4b (asi 3 GB). Bez grafické karty se
  překládá pomalu – kniha může trvat i hodiny. Pokud chcete jen překlad bez internetu a bez čekání,
  je jednodušší vestavěný „Offline v počítači“.

1. Stáhněte a nainstalujte Ollama z https://ollama.com (Download → Windows).
   Po instalaci běží na pozadí – ikona lamy vpravo dole u hodin. Nemusí ale běžet pořád:
   Překladač si ji sám spustí (skrytě, bez ikony), až ji potřebuje, a po zavření ji zase ukončí
   (Nastavení → Ollama → Spouštění Ollamy). Ollamě pak můžete vypnout spouštění s Windows:
   Nastavení Windows → Aplikace → Po spuštění → Ollama. Když ji program nenajde (jiná složka
   instalace), napište cestu k ollama.exe do pole „Cesta k ollama.exe“.
2. V příkazovém řádku (Win+R → cmd) stáhněte model:
      ollama pull gemma3:12b        (nebo:  ollama pull aya-expanse:8b  /  ollama pull gemma3:4b)
   Jednodušší: tady v Nastavení → Ollama vyberte model v seznamu Model (✓ stažený, ⬇ ke stažení) a klikněte
   ⬇ Stáhnout – průběh ukáže výpis jako příkazový řádek pod tlačítky a po stažení se zase schová.
3. Kontrola: příkaz  ollama list  vypíše stažené modely. V prohlížeči adresa
   http://localhost:11434 musí ukázat „Ollama is running“.
4. Tady nechte v poli „Adresa“ http://localhost:11434, do pole „Model“ napište přesný název
   z „ollama list“ (např. gemma3:4b), Uložit → Otestovat.

ČASTÉ CHYBY
  „neběží žádný server (spojení odmítnuto)“ – Ollama není nainstalovaná, program nenašel ollama.exe
    (napište cestu v Nastavení), nebo je spouštění Ollamy programem vypnuté a Ollama neběží.
  „model nenalezen (HTTP 404)“ – model není stažený nebo je v Nastavení napsaný jinak než v „ollama list“.
  Ollama na jiném počítači v síti: tam nastavte proměnnou prostředí OLLAMA_HOST=0.0.0.0, restartujte
    Ollama, povolte port 11434 ve firewallu a sem napište http://IP-adresa-počítače:11434.
  Překlad je velmi pomalý – model se nevešel do grafické karty a běží na procesoru (využití karty je
    vidět pod ukazatelem průběhu). Zvolte menší model (aya-expanse:8b, gemma3:4b).
  „out of memory“ / Ollama spadne – málo paměti; zavřete jiné programy nebo zvolte menší model.
ODKAZY
  Stažení: https://ollama.com/download
  Modely: https://ollama.com/library""",

    "llamacpp": """llama.cpp – AI model ve vašem počítači bez Ollamy (zdarma, offline)

Co to je: program, který spouští jazykové modely (Gemma, Qwen, Aya…) přímo ve vašem počítači. Je to stejný
„motor“, který používá uvnitř Ollama – tady ho ale Překladač stáhne a spouští sám, nic neinstalujete.

1. Zvolte Model:
   • Gemma 3 12B (7,3 GB) – nejlepší čeština; pro grafickou kartu s 8 GB (např. RTX 3050, 3060, 4060).
   • Qwen 3 8B / Aya Expanse 8B (5 GB) – celé se vejdou do karty s 8 GB, rychlejší.
   • Gemma 3 4B (2,5 GB) – pro slabší počítač nebo kartu se 4–6 GB.
2. Sestavení nechte Automaticky – s kartou NVIDIA se stáhne verze CUDA (nejrychlejší), jinak Vulkan
   (AMD, Intel). „Jen procesor“ funguje všude, ale je pomalé.
3. Vyberte model v seznamu Model (✓ stažený, ⬇ ke stažení) a klikněte ⬇ Stáhnout – stejně jako u Ollamy.
   Výpis pod tlačítky ukáže průběh, model se na zkoušku spustí a výpis se pak schová. Stáhne se program (CUDA asi 600 MB) a model do složky
   %APPDATA%\\Prekladac\\llama.cpp. Přerušené stahování příště naváže. Model se dá stáhnout i později –
   program ho stáhne sám při prvním použití.
4. Vyberte llama.cpp jako službu: v překladu, v Napsat knihu, u redaktora nebo v přepisu kapitol.

Jak to běží: program spustí llama-server skrytě na pozadí (bez okna), až je potřeba, a po zavření programu ho
ukončí. Před kreslením obrázků (Stable Diffusion, FLUX) ho na chvíli ukončí, aby grafická karta byla volná.
Odpovědi hlídá „gramatika“ podle schématu – model nemůže vrátit rozbitý JSON.

Vlastní model: do pole Vlastní model GGUF napište cestu k souboru .gguf (např. stažený z
https://huggingface.co).

ČASTÉ CHYBY
• „nedostatek paměti grafické karty“ – zvolte menší model nebo menší Kontext, zavřete kreslení obrázků.
• „ovladač NVIDIA je starý“ – aktualizujte ovladač (https://www.nvidia.com/cs-cz/drivers/), nebo zvolte
  Sestavení Vulkan.
• „port drží jiný program“ – ve Správci úloh ukončete „llama-server“ a zkuste to znovu.
• Stahování se přerušilo – klikněte znovu na ⬇ Stáhnout, naváže se.
Výpis serveru při potížích: %APPDATA%\\Prekladac\\llama.cpp\\llama-server.txt
Program llama.cpp: https://github.com/ggml-org/llama.cpp

Licence: llama.cpp je MIT. Modely mají vlastní licence (Gemma – Gemma Terms of Use, Qwen – Apache 2.0,
Aya Expanse – jen nekomerční použití); program je nevkládá, stahujete si je sami z Hugging Face.
""",

    "libre": """LibreTranslate – vlastní překladový server (zdarma, offline, pro pokročilé)

1. NEJDŘÍV: POTŘEBUJETE HO VŮBEC?
  Pro jeden počítač ho nepotřebujete. Vestavěný překladač „Offline v počítači“ používá stejné
  jazykové modely (Argos) a nic se k němu neinstaluje: Nastavení → Součásti → Offline překlad →
  zaškrtnout jazyky → Stáhnout.
  Vlastní server se hodí, když chcete:
    • jeden server pro víc počítačů v domácnosti (modely se stahují jen jednou),
    • překládat na výkonnějším počítači nebo NAS, zatímco pracujete na notebooku,
    • webovou stránku pro rychlý překlad v prohlížeči (http://localhost:5000).
  Kvalita češtiny je slabší než u DeepL, Gemini nebo Claude. Výhoda: text neopouští váš počítač.

2. NEJJEDNODUŠŠÍ – TLAČÍTKO ⬇ NAINSTALOVAT A SPUSTIT (doporučeno)
  Python instalovat nemusíte. Když v počítači není Python 3.12 nebo 3.13 (třeba máte jen novější
  3.14/3.15, pro který LibreTranslate zatím nemá balíčky), program si stáhne vlastní Python 3.12
  jen pro LibreTranslate (oficiální balíček z python.org, asi 15 MB, rozbalí se do složky programu).
  Váš Python zůstane beze změny a nic se do Windows neinstaluje.
    a) (nepovinné) Máte-li Python 3.12 nebo 3.13, program ho použije.
    b) Tady v Nastavení → Služby a klíče → LibreTranslate nechte Adresu serveru
       http://localhost:5000 a tlačítkem 🌐 Vybrat jazyky… zaškrtněte jazyky, které potřebujete
       (angličtina je vždy, překládá se přes ni). Další jazyky jde kdykoli doplnit stejně –
       běžící server se spustí znovu a nové jazyky stáhne.
    c) Klikněte na ⬇ Nainstalovat a spustit. Průběh se píše pod tlačítky:
         „Python … nalezen“ (nebo „program použije vlastní“) → „Instaluji LibreTranslate…“ (i desítky minut, stahuje se kolem 1–2 GB)
         → „spouštím ho na pozadí“ → napoprvé stahuje jazyky (několik minut)
         → „✓ LibreTranslate běží“.
       Máte-li LibreTranslate už nainstalovaný (třeba „pip install libretranslate“), program ho najde
       a instalaci přeskočí.
    d) Klikněte na ✔ Otestovat. Hotovo – v hlavním okně zvolte překladač LibreTranslate.
  Dál se o nic starat nemusíte: když překládáte přes LibreTranslate, program server spustí sám
  (bez okna) a po zavření programu ho ukončí. Kdo server spouští sám, nastaví
  Spouštění serveru → „Ne“.
  Kde co je: instalace ve složce %APPDATA%\\Prekladac\\libretranslate (vlastní Python ve složce
  %APPDATA%\\Prekladac\\python312), výpis serveru v souboru
  %APPDATA%\\Prekladac\\libretranslate-serve.txt (obojí otevřete napsáním cesty do Win+R).

3. KDYŽ TO NEJDE – CO ZKUSIT
  „Stažení Pythonu“ se nepovedlo
    → Zkontrolujte internet; antivirus nebo firemní proxy může stahování z api.nuget.org blokovat.
      Jinak nainstalujte Python 3.13 sami z https://www.python.org (zaškrtněte „Add python.exe
      to PATH“), zavřete a otevřete Překladač a klikněte na tlačítko znovu – použije se ten.
    → Otevře se Microsoft Store? To je jen zástupce, ne Python: v Nastavení Windows → Aplikace →
      Pokročilá nastavení aplikací → Aliasy pro spouštění aplikací vypněte „python.exe“.
  „Failed to create Python minor version link directory … os error 448“ (verze 1.0.308)
    → Chyba nástroje uv: Windows nedovolí projít přípojným bodem (junction), který uv vytváří.
      Od další verze program uv nepoužívá – stačí aktualizovat a kliknout na tlačítko znovu.
  „LibreTranslate se hned ukončil: … FileExistsError: [WinError 183] … libretranslate-files-translate“
    → Server si při startu zakládá pracovní složku v dočasné složce Windows a spadl, když ji zrovna
      zakládalo i jiné spuštění LibreTranslate (třeba ručně spuštěné mimo program), nebo když do
      C:\\Windows\\TEMP váš účet nevidí. Od další verze (po 1.0.321) má server vlastní dočasnou složku
      %APPDATA%\\Prekladac\\libretranslate-tmp s pracovní složkou založenou předem – stačí aktualizovat.
  „Instalace LibreTranslate skončila chybou“ (v hlášce je poslední výpis pipu)
    → „metadata-generation-failed“, „wheel“ nebo „Microsoft Visual C++“ (třeba u numpy) znamená,
      že Python je na některý balíček moc nový. Program to pozná a sám to zkusí znovu s vlastním
      Pythonem 3.12. Kdyby chyba zůstala, smažte složku %APPDATA%\\Prekladac\\libretranslate
      a klikněte na tlačítko znovu.
    → „No space left“ / „Nedostatek místa“: uvolněte na disku C: asi 5 GB.
    → Chyba připojení nebo certifikátu: zkontrolujte internet; antivirus nebo firemní proxy může
      stahování blokovat – zkuste to na chvíli bez kontroly HTTPS v antiviru.
    → Instalace se zdá zaseknutá: u balíčku torch je dlouho ticho (stahuje se přes 200 MB). Na
      pomalém disku nebo připojení počkejte i 30 minut.
  „Server se nespustil“ / „LibreTranslate se hned ukončil“
    → „port 5000 už používá jiný program“: běží jiný LibreTranslate (okno příkazového řádku,
      Docker) – zavřete ho, nebo ve Správci úloh ukončete „libretranslate.exe“ / „python.exe“.
      Případně změňte Adresu serveru na http://localhost:5001.
    → Jiný důvod: otevřete výpis %APPDATA%\\Prekladac\\libretranslate-serve.txt – poslední řádky
      řeknou proč. Častá pomoc: smazat složku %APPDATA%\\Prekladac\\libretranslate a nainstalovat
      znovu (s Pythonem 3.13).
  „nerozběhl se do 15 min“
    → Napoprvé stahuje jazykové modely; na pomalém připojení to trvá. Server se spouští dál –
      za pár minut klikněte na ✔ Otestovat. Méně jazyků v poli Jazyky serveru = rychlejší start.
  „neběží žádný server (spojení odmítnuto)“ při překladu
    → Spouštění serveru je „Ne“ a server neběží – přepněte na „Program ho spustí sám“, nebo ho
      spusťte sami. U adresy jiného počítače musí server běžet tam (bod 6).
  Překlad je velmi pomalý
    → Server překládá na procesoru. Pomůže méně jazyků v Jazycích serveru, výkonnější počítač,
      nebo pro jeden počítač „Offline v počítači“ (bez serveru, stejné modely).
  Chcete začít úplně znovu
    → Zavřete Překladač, smažte ve složce %APPDATA%\\Prekladac složky libretranslate
      a python312 a soubor libretranslate-serve.txt, otevřete Překladač a klikněte na tlačítko znovu.

4. RUČNĚ V PŘÍKAZOVÉM ŘÁDKU (když tlačítko nechcete)
  Potřebujete Python 3.12 nebo 3.13 (s novějším instalace balíčků selže). Win+R → cmd → Enter,
  příkazy pište po jednom, každý potvrďte Enterem:
        cd /d %USERPROFILE%
        py -3.13 -m venv libretranslate
        libretranslate\\Scripts\\python -m pip install --upgrade pip
        libretranslate\\Scripts\\pip install libretranslate
        libretranslate\\Scripts\\libretranslate --load-only en,cs,de
  Hotovo je, když se objeví „Running on http://127.0.0.1:5000“. Okno nechte otevřené (zavřením se
  server vypne) a tady nastavte Spouštění serveru → „Ne“, Uložit → ✔ Otestovat.
  Máte LibreTranslate z „pip install libretranslate“? Kde je, ukáže where libretranslate (nebo
  py -m pip show libretranslate → řádek Location: …\\Lib\\site-packages, program je v …\\Scripts).
  Tlačítko ⬇ Nainstalovat a spustit ho najde samo.

5. DOCKER (server běží sám i bez Překladače)
  1. Nainstalujte Docker Desktop (https://www.docker.com/products/docker-desktop/).
  2. V příkazovém řádku jednou spusťte:
        docker run -d --name libretranslate --restart unless-stopped -p 5000:5000 -e LT_LOAD_ONLY=en,cs,de -v lt-local:/home/libretranslate/.local libretranslate/libretranslate
     Server pak běží na pozadí a po restartu počítače se spustí sám (když běží Docker Desktop).
  3. Tady nastavte Spouštění serveru → „Ne“, Uložit → ✔ Otestovat.
  Aktualizace: docker pull libretranslate/libretranslate, pak docker rm -f libretranslate a znovu
  příkaz z bodu 2.

6. SERVER PRO CELOU DOMÁCÍ SÍŤ (jiný počítač, NAS)
  1. Na serveru spusťte LibreTranslate s --host 0.0.0.0 (jinak odpovídá jen sám sobě):
        libretranslate --host 0.0.0.0 --load-only en,cs,de
     (v Dockeru je to samo).
  2. Na serveru povolte ve Windows Defender Firewall příchozí spojení na port 5000
     (Upřesnit nastavení → Příchozí pravidla → Nové pravidlo → Port → TCP 5000).
  3. IP adresu serveru ukáže příkaz ipconfig („Adresa IPv4“, např. 192.168.1.20).
  4. Tady do Adresy serveru napište http://192.168.1.20:5000, Spouštění serveru → „Ne“,
     Uložit → ✔ Otestovat.
  „odmítl spojení“ u adresy v síti = chybí --host 0.0.0.0 nebo pravidlo ve firewallu.
  Server nevystavujte do internetu (přesměrováním portu na routeru). Kdo by ho tam chtěl mít,
  ať ho spustí s --api-keys a klíče vytvoří příkazem ltmanage keys add 1000 – klíč patří sem
  do pole „API klíč“.

VEŘEJNÝ SERVER
  libretranslate.com nabízí stejný server za měsíční poplatek (klíč zadáte sem). Pro občasný
  překlad je výhodnější Google Cloud, DeepL Free nebo Gemini – mají bezplatné limity.

ODKAZY
  Projekt: https://github.com/LibreTranslate/LibreTranslate
  Veřejný server: https://libretranslate.com
  Python: https://www.python.org/downloads/windows/

Licence: LibreTranslate je pod licencí AGPL-3.0; Překladač s ním jen komunikuje přes síť a nic
z něj neobsahuje.""",

    "openai": """OpenAI-kompatibilní služby – OpenRouter, DeepSeek, OpenAI, Mistral, Groq…

Všechny tyto služby mají stejné rozhraní; vyplníte jen Adresu API, API klíč a Model:

  Služba       Adresa API                          Příklad modelu              Cena
  OpenRouter   https://openrouter.ai/api/v1        openrouter/free             zdarma s limity (i placené)
  DeepSeek     https://api.deepseek.com/v1         deepseek-chat               velmi levné
  OpenAI       https://api.openai.com/v1           (aktuální model z webu)     placené
  Mistral      https://api.mistral.ai/v1           mistral-large-latest        placené, zkušební úroveň
  Groq         https://api.groq.com/openai/v1      (model z jejich webu)       bezplatná úroveň s limity

OPENROUTER – NEJSNAZŠÍ (jeden účet, stovky modelů, i zdarma)
  1. Klikněte na 🔑 Přihlásit k OpenRouteru. Otevře se prohlížeč – přihlaste se (nebo zaregistrujte)
     a klikněte na Authorize (Povolit). Program sám dostane klíč (uloží ho šifrovaně) a vyplní Adresu API.
  2. Nabídne se 📋 Modely zdarma… – nejjistější je „Free Models Router“ (openrouter/free): sám vybere
     model zdarma, který právě funguje. Stálejší styl překladu dá jeden konkrétní model s „(free)“,
     např. Nemotron, DeepSeek, Llama, Qwen nebo GLM.
  3. ✔ Otestovat.
  Jednorázové nastavení účtu, bez kterého modely zdarma nejdou:
     https://openrouter.ai/settings/privacy – u ZDR zvolte první možnost „Žádné modely“ (ne „Všechny
     modely“ ani „pouze ověřené ZDR“) a povolte koncové body zdarma, které mohou ukládat vstupy / trénovat.
     Text, který pošlete modelu zdarma, si pak poskytovatel může uchovat – na soukromé knihy raději
     Ollama v počítači nebo placený model.

OPENROUTER – CO ZNAMENAJÍ CHYBY
  Při přihlášení „This workspace requires at least one tag on new API keys“
    → dole na stránce v poli Tags napište štítek (např. prekladac), Add, pak Authorize.
  Prohlížeč po povolení ukáže „localhost odmítl připojení“
    → zkopírujte adresu z řádku prohlížeče (http://localhost:3000/?code=…) a v hlášce programu
      klikněte na 📋 Vložit adresu z prohlížeče… Kód platí jen pro poslední zahájené přihlášení.
  „ZDR violation“ / „Provider ZDR not verified“ / „guardrail restrictions and data policy“ (HTTP 404)
    → nastavení soukromí účtu (výše): u ZDR „Žádné modely“.
  „No allowed providers are available for the selected model“ (HTTP 404)
    → účet má seznam povolených poskytovatelů a model nabízí jiný. Zvolte model od povoleného
      (hláška je vypíše, např. nvidia → Nemotron), nebo omezení zrušte v nastavení účtu:
      https://openrouter.ai/settings/preferences (Allowed providers).
  „Provider returned error“ (HTTP 404), např. od Nvidia
    → poskytovatel model zrovna nemá spuštěný – chyba na jeho straně. Zkuste později, jiný model,
      nebo Free Models Router.
  „HTTP 402“ – model je placený a na účtu není kredit → model s „(free)“, nebo dobijte kredit.
  „HTTP 429“ – denní nebo minutový limit modelů zdarma (bez dobitého kreditu jen desítky požadavků
    denně, po dobití aspoň 10 USD řádově tisíc – modely zdarma kredit nečerpají). Program počká;
    při denním limitu pokračujte zítra. Aktuální limity: https://openrouter.ai/docs/api-reference/limits
  „HTTP 401 … Incorrect API key“ – klíč je neplatný nebo patří jiné službě než Adresa API.
    Přihlaste se znovu tlačítkem 🔑 – klíč i adresa se vyplní samy.
  Model nepřekládá (hudba, obrázky) – je určený k něčemu jinému (např. Lyria tvoří hudbu);
    v nabídce 📋 Modely zdarma… jsou jen modely na text.
  Odkazy: klíče https://openrouter.ai/settings/keys · modely zdarma https://openrouter.ai/models?max_price=0
    · soukromí https://openrouter.ai/settings/privacy · využití https://openrouter.ai/activity

OSTATNÍ SLUŽBY (ručně)
  1. Zaregistrujte se a vytvořte API klíč:
       DeepSeek https://platform.deepseek.com/api_keys · OpenAI https://platform.openai.com/api-keys
       Mistral https://console.mistral.ai/api-keys · Groq https://console.groq.com/keys
  2. Placené služby se dobíjejí kreditem předem – žádný měsíční paušál.
  3. Vyplňte Adresu API, API klíč a přesný název modelu (z dokumentace služby). Adresa musí patřit
     ke stejné službě jako klíč. Klíče OpenRouteru („sk-or-…“) a Groq („gsk_…“) program pozná a při
     prázdné adrese použije správnou sám. Do pole Klíč dejte jen klíč – ne ukázku z webu
     („export OPENAI_API_KEY=…“, „Bearer …“, „<OPENROUTER_API_KEY>“).
  4. Uložit → ✔ Otestovat.
  Chyby: 401 = špatný klíč nebo jiná služba než adresa · 402 / „insufficient balance“ = dobít kredit ·
  404 = špatný název modelu · 429 = limit, program počká.

Hodí se pro překlad i pro „Napsat knihu“. Kvalita češtiny se liší podle modelu – vyzkoušejte
nejdřív krátký text nebo knihu o 3 kratších kapitolách.""",
    "azure_speech": """Hlasy Microsoft Azure pro čtení nahlas – zdarma 500 000 znaků měsíčně (úroveň F0)

Přirozené české hlasy Vlasta (žena) a Antonín (muž), slovenské Viktória a Lukáš.
Čtou se přes internet; text odstavce se pošle do Microsoftu a vrátí se zvuk.

1. Účet Azure: https://azure.microsoft.com/free (stejný jako pro Azure Translator).
2. Otevřete https://portal.azure.com, nahoře vyhledejte „Speech service“ (Služba Speech)
   a klikněte na „+ Vytvořit“.
3. Vyplňte: Předplatné, Skupina prostředků (např. prekladac), Oblast (např. West Europe),
   Název (libovolný jedinečný), Cenová úroveň: Free F0.
4. „Zkontrolovat a vytvořit“ → „Vytvořit“ → „Přejít k prostředku“.
5. V levém menu „Klíče a koncový bod“ zkopírujte KLÍČ 1 a Umístění/oblast (např. westeurope)
   do polí v Nastavení. Pozor: je to jiný klíč než u Translatoru (jiná služba).
6. Uložit → Otestovat. Ve čtečce pak v kartě Čtení → Nahlas vyberte hlas „Vlasta“ nebo „Antonín“.

Celá kniha mívá 300 000 – 600 000 znaků; nad měsíční limit F0 služba čtení odmítne (nic se neúčtuje).

KDYŽ TO NEJDE
  „HTTP 401“ – klíč je od služby Translator místo Speech, nebo nesedí oblast (např. westeurope).
  „HTTP 429“ – limit F0 (požadavky nebo znaky za měsíc); čtení se na chvíli zastaví.
  Hlas nečte, i když test prošel – zkontrolujte internet; bez něj čte hlas v počítači (Jirka).
ODKAZY
  Portál: https://portal.azure.com
  Ceník: https://azure.microsoft.com/pricing/details/cognitive-services/speech-services/
  Ukázky hlasů: https://speech.microsoft.com/portal/voicegallery""",
    "webdav": """Synology / WebDAV – knihy a čtení v počítači i v telefonu přes vlastní NAS

Místo Google Disku použijete svůj Synology NAS (nebo Nextcloud, ownCloud či jiný WebDAV server). Na serveru
vznikne složka „Překladač“ s knihami (EPUB) a souborem sync.json (místo čtení, záložky, označené a poznámky).
Data neopustí váš NAS.

1. Balíček WebDAV Server
   V DSM otevřete Centrum balíčků → vyhledejte „WebDAV Server“ → Instalovat → Otevřít.
   Zapněte HTTP (port 5005) a/nebo HTTPS (port 5006) → Použít.

2. Uživatel a sdílená složka (doporučeno)
   Ovládací panel → Sdílená složka → Vytvořit, např. „knihy“.
   Ovládací panel → Uživatel a skupina → Vytvořit uživatele, např. „ctecka“ se silným heslem,
   oprávnění Čtení/zápis jen ke složce „knihy“. (Funguje i váš běžný účet, zvláštní je bezpečnější.)

3. Adresa
   - Doma (stejná Wi-Fi): http://192.168.1.10:5005/knihy  (místo 192.168.1.10 adresa NAS,
     najdete ji v DSM → Ovládací panel → Síť nebo v aplikaci Synology Assistant)
   - Z internetu: https://vas-nas.synology.me:5006/knihy – Ovládací panel → Externí přístup → DDNS
     (adresa …synology.me), Zabezpečení → Certifikát → Přidat → Let's Encrypt, a na routeru přesměrujte port 5006.
     QuickConnect s WebDAV nefunguje.
   Za adresu vždy dejte název sdílené složky (u vlastního účtu může být „home“).

4. Nastavení v Překladači
   Sem vyplňte adresu, uživatele a heslo → Uložit → ✔ Otestovat. Po úspěšném testu se synchronizace přepne
   na Synology (Čtečka → Moje knihy → ☁ → Synology / WebDAV).
   Vlastní certifikát NAS (adresa https://192.168…): zaškrtněte „Důvěřovat vlastnímu certifikátu NAS“ –
   jen v domácí síti. Heslo se ukládá šifrovaně jen v tomto počítači.

5. Telefon
   Aplikace pro Android: Nastavení → Služby a klíče → Synchronizace → Synology / WebDAV → stejná adresa,
   uživatel a heslo → ✔ Otestovat. Telefon nevěří vlastním certifikátům – doma použijte http://…:5005,
   z internetu https s certifikátem Let's Encrypt.

Časté chyby
- HTTP 401 – špatný uživatel nebo heslo (u Synology pozor na dvoufázové ověření – pro WebDAV zvláštní účet).
- HTTP 403 – uživatel nemá právo zápisu do sdílené složky.
- HTTP 404 / 409 – v adrese chybí nebo je špatně název sdílené složky.
- „Server není dostupný“ – NAS je vypnutý, jiný port, nebo jste mimo domácí síť s místní adresou.
- Chyba certifikátu u adresy https://192.168… – zaškrtněte „Důvěřovat vlastnímu certifikátu NAS“ (jen doma),
  nebo použijte certifikát Let's Encrypt.

Odkazy
- Synology WebDAV Server: https://kb.synology.com/cs-cz/DSM/help/WebDAVServer/webdav_server
- Synology DDNS: https://kb.synology.com/cs-cz/DSM/help/DSM/AdminCenter/connection_ddns
""",
    "vlastni_hlas": """Vlastní hlas – čtení nahlas a audioknihy bez internetu, zdarma

Z vašich nahrávek se natrénuje hlas Piper (stejný typ jako Jirka, ale s vaším hlasem). Hotový hlas je malý soubor
(asi 60 MB), běží rychle i na slabém počítači a čte bez internetu ve čtečce i v audioknize.

1. Nahrání (v Překladači, asi 30–60 minut, dá se po částech)
   Nastavení → Součásti → Vlastní hlas → 🎙 Nahrávací studio. Čtěte zobrazené věty (mezerník = začít / hotovo).
   Začíná se 40 větami se všemi českými hláskami; „➕ Přidat věty z knihy“ přidá další z české knihy.
   Pro dobrý hlas nahrajte aspoň 300 vět, lépe 600–1000. Tipy: tichá místnost, stále stejná vzdálenost
   od mikrofonu, přirozené tempo; když studio ukáže ⚠, větu nahrajte znovu.

2. Export
   „📦 Export pro trénování“ uloží ZIP (nahrávky a texty vět).

3. Trénování zdarma v Google Colab (v prohlížeči, s grafikou od Googlu)
   Otevřete sešit: https://colab.research.google.com/github/Micha741/Micha741/blob/main/prekladac/tools/vlastni_hlas_colab.ipynb
   Nahoře Runtime → Změnit typ běhového prostředí → GPU (T4). Spouštějte buňky postupně (▶):
   připojí se Google Disk (ukládá se tam průběh), nainstaluje se trénování, nahrajete ZIP (nejspolehlivěji
   na Google Disk do složky „Prekladac-vlastni-hlas“ – drive.google.com, přetáhnout ZIP), hlas se dotrénuje
   z Jirky, buňka 6 přehraje ukázku a buňka 7 stáhne hotový hlas: soubory „jméno.onnx“ a „jméno.onnx.json“.
   Kolik to trvá: projekt Piper doporučuje 2000 epoch; s hodinou nahrávek je to na bezplatné grafice T4
   řádově desítky hodin. Bezplatný Colab se po několika hodinách odpojí – průběh zůstává na vašem Disku
   a spuštěním buněk 1–5 se pokračuje (klidně další den). Mezivýsledek si poslechnete buňkou 6 kdykoli;
   často zní dobře už dřív. Rychlejší je Colab Pro nebo počítač s grafikou NVIDIA.

3b. Nebo trénování ve vlastním počítači s grafikou NVIDIA (rychlejší než bezplatný Colab, bez odpojování)
   Stačí GeForce s 6–8 GB (např. RTX 3050, 3060, 4060) a Windows 10/11. Radeon a Intel neumí.
   Jednou: aktuální ovladač NVIDIA (nvidia.com nebo GeForce Experience), pak Start → napište „cmd“ →
   Spustit jako správce → zadejte  wsl --install  → restart počítače → otevře se Ubuntu, zvolte jméno a heslo.
   Pak: Nastavení → Součásti → Vlastní hlas → 🖥 Trénovat v tomto počítači → ▶ Spustit.
   Otevře se okno s průběhem; první spuštění vše nainstaluje (asi 15 minut, stáhne se i Jirka 849 MB).
   Okno můžete kdykoli zavřít (Ctrl+C) a později pokračovat – průběh zůstává. „🔊 Ukázka z průběhu“ vytvoří
   hlas z dosavadního tréninku, „📥 Načíst natrénovaný hlas“ ho přidá do čtečky a audioknihy.
   Kolik to trvá: s 300 větami na RTX 3050 zhruba 10–20 hodin pro 2000 epoch; často zní dobře už po 1000.
   Při nedostatku paměti grafiky se dávka sama zmenší.

4. Import
   Oba soubory dejte do jedné složky → Nastavení → Součásti → 📥 Importovat hlas (.onnx).
   Hlas se objeví ve čtečce (Čtení nahlas → hlas) a v audioknize (okno knihy → Kniha → Audiokniha).
   Importovat jde i jakýkoli jiný hlas Piper (.onnx s .onnx.json), třeba z https://huggingface.co/rhasspy/piper-voices.

4b. Hlas i v telefonu (aplikace Překladač pro Android, bez internetu)
   Nastavení → Součásti → Vlastní hlas → 📱 Poslat hlas do telefonu… → vyberte hlas. Nahraje se na Google Disk
   nebo Synology (stejné nastavení jako synchronizace knih, složka Překladač).
   V telefonu: otevřete knihu → 🔊 čtení nahlas → 🗣 → ☁ Z Disku / Synology → klepněte na hlas (asi 60 MB,
   nejlépe přes Wi-Fi). Pak čte tímto hlasem bez internetu. Jde to i bez Disku: zkopírujte oba soubory
   (.onnx a .onnx.json) do telefonu a zvolte 📁 Ze souborů. Podržením prstu na hlasu ho z telefonu odeberete.

Kvalita: s 600+ kvalitními nahrávkami bývá vlastní hlas znatelně přirozenější než Jirka; dokonalost cloudových
hlasů (Chirp 3 HD) ale offline hlas Piper nedosáhne. Nahrávejte jen svůj hlas, nebo hlas člověka, který s tím souhlasí.

5. Trénink ručně v okně WSL (Debian / Ubuntu)
   Skript stáhnete do domovské složky Linuxu:
     curl -fL -o ~/trenovat_hlas.sh https://raw.githubusercontent.com/Micha741/Micha741/main/prekladac/assets/trenink/trenovat_hlas.sh
   Trénink (složka se ZIPem ze studia, např. C:\\HlasTrenink → /mnt/c/HlasTrenink):
     bash ~/trenovat_hlas.sh /mnt/c/HlasTrenink
   Ukázka z průběhu ve druhém okně WSL (trénink běží dál):
     bash ~/trenovat_hlas.sh /mnt/c/HlasTrenink --export
   Hlas a ukazka.wav se uloží do podsložky hotovo. Další volby: --znovu (od Jirky), --zaloha, --davka 4.
   Když trénink běží, nestahujte skript znovu pod stejným jménem – uložte ho pod jiným (např. ~/ukazka_hlas.sh).

Časté potíže při tréninku
- „Epoch 564: 57% … 69/120 … 1.51it/s“ – trénink běží: číslo epochy, kroky v epoše, rychlost. Opakování řádku
  je jen ukazatel průběhu. Upozornění „…treespec.is_leaf()… instead“ nevadí.
- „No such file or directory“ – skript je v domovské složce Linuxu: pište bash ~/trenovat_hlas.sh (s ~/).
- Ctrl+C v okně WSL trénink ukončí (nekopíruje). Kopírovat: označit myší a Ctrl+Shift+C nebo pravé tlačítko.
  Přerušený trénink pokračuje dalším spuštěním od poslední uložené epochy.
- „CUDA out of memory“ – skript sám zmenší dávku až na 2. Pomůže zavřít programy, které používají grafiku
  (hry, video v prohlížeči, Ollama), nebo --davka 2. Nahrávky delší než 25 s skript vynechá a vypíše.
- „cuMemSetAccess … Failed to create GPU mapping“ – starý skript; stáhněte nový.
- „Processed N utterance(s)“ je výrazně méně než nahraných vět – starý export ZIP se slitými větami (rovné
  uvozovky); exportujte ZIP znovu v aktuální verzi Překladače.
- „AttributeError … torch.jit“ nebo IndexError v Piperu – starý skript; nový sám použije Piper 1.8.0 a opraví ho.
- Chybí ukazka.wav – skript vypíše důvod; hlas (.onnx) je hotový i bez ní a jde načíst do Překladače.

Odkazy
- Piper: https://github.com/OHF-Voice/piper1-gpl
- WSL: https://learn.microsoft.com/windows/wsl/install
- Ovladač NVIDIA: https://www.nvidia.com/Download/index.aspx
- Google Colab: https://colab.research.google.com
""",
    "gdrive": """Google Disk – knihy a čtení v počítači i v telefonu (zdarma)

Začnete číst v počítači a pokračujete v telefonu – a obráceně. Na vašem Google Disku vznikne složka „Překladač“
s knihami (EPUB) a souborem sync.json (místo čtení, záložky, označené a poznámky). Program vidí jen soubory,
které sám vytvořil – zbytek vašeho Disku ne. Přihlašovací klíč si jednou vytvoříte sami (Google to u vlastních
aplikací vyžaduje), zabere to asi 15 minut a je zdarma.

1. Projekt
   Otevřete https://console.cloud.google.com, nahoře „Vybrat projekt“ → „Nový projekt“, název např. Překladač → Vytvořit.

2. Zapnout Google Drive API
   https://console.cloud.google.com/apis/library/drive.googleapis.com → Povolit (Enable).

3. Přihlašovací obrazovka (Google Auth Platform)
   https://console.cloud.google.com/auth/overview → Začínáme (Get started):
   název aplikace „Překladač“, váš e-mail, Cílová skupina (Audience): Externí (External), kontaktní e-mail → Vytvořit.
   Pak v části Cílová skupina (Audience) klikněte na „Publikovat aplikaci“ (Publish app) → V produkci.
   Bez toho Google přihlášení každých 7 dní zruší. Ověření od Googlu není potřeba – program chce jen přístup
   k vlastním souborům (drive.file).

4. Oprávnění
   Přístup k datům (Data access) → Přidat nebo odebrat rozsahy → do pole vložte
   https://www.googleapis.com/auth/drive.file → Přidat do tabulky → Aktualizovat → Uložit.

5. Klient pro přihlášení kódem
   Klienti (Clients) → Vytvořit klienta → Typ aplikace: „TV a zařízení s omezeným vstupem“
   (TVs and Limited Input devices) → název Překladač → Vytvořit.
   Zkopírujte „ID klienta“ a „Tajný klíč klienta“ a vložte je sem do Nastavení → Uložit.
   Klíče se ukládají zašifrovaně jen v tomto počítači – nikomu je neposílejte.

6. Přihlášení
   Klikněte na „🔑 Přihlásit k Disku“. Program ukáže kód – otevřete https://www.google.com/device (klidně
   v telefonu), zadejte kód, vyberte svůj účet Google a povolte přístup. Google může ukázat
   „Aplikace není ověřená“ – je to vaše vlastní aplikace: Rozšířené → Přejít na Překladač.

7. Telefon
   V aplikaci pro Android: Nastavení → Služby a klíče → Google Disk → stejné ID klienta a tajný klíč →
   Přihlásit. Pak Číst → ☁ Synchronizovat.

Jak to funguje
- Při otevření knihy ve čtečce se stáhne místo čtení z Disku – když jste mezitím četli v telefonu, kniha se otevře
  tam. Při čtení se změny po chvíli nahrají zpět (stačí internet).
- Kniha, kterou čtete, se na Disk nahraje jako EPUB, aby se dala otevřít v telefonu. Knihy z telefonu najdete
  ve Čtečce → Moje knihy → ☁ Google Disk.
- Stejná kniha se pozná podle názvu a autora. Smazaná záložka nebo označení zmizí i ve druhém zařízení.

Časté chyby
- „Google nezná ID klienta“ – klient musí být typu „TV a zařízení s omezeným vstupem“, ID a klíč bez mezer.
- „Není zapnuté Google Drive API“ – krok 2, pak pár minut počkejte.
- „Přihlášení vypršelo“ – aplikace není publikovaná (krok 3), přihlaste se znovu.
- „Aplikace není ověřená“ – je to vaše vlastní aplikace: Rozšířené → Přejít na Překladač.
- „Přístup zablokován … neprošla procesem ověření Googlem“ (Chyba 403: access_denied) – aplikace je ještě
  v režimu Testování: https://console.cloud.google.com/auth/audience → „Publikovat aplikaci“ → Potvrdit
  (nebo dole „Testovací uživatelé“ → Přidat uživatele → váš e-mail Google). Pak se přihlaste znovu.

Odkazy
- Konzole: https://console.cloud.google.com
- Přihlášení kódem: https://www.google.com/device
- Váš Google Disk: https://drive.google.com
""",
    "google_tts": """Hlasy Google Cloud pro čtení nahlas a audioknihy (Chirp 3 HD a Wavenet)

Google Chirp 3 HD – nejnovější a nejpřirozenější hlasy Googlu (intonace, pauzy, dech): česky Kore a Aoede (ženy),
Charon a Puck (muži). Starší Wavenet je levnější, ale zní strojověji. Čte se přes internet a platí se podle
počtu znaků.

CENA (ceník Google Cloud, prosinec 2026 – může se změnit: https://cloud.google.com/text-to-speech/pricing)
  Hlasy             Zdarma každý měsíc     Potom
  Chirp 3 HD        1 milion znaků         30 USD za 1 milion znaků (0,00003 USD za znak)
  Wavenet           4 miliony znaků        4 USD za 1 milion znaků
  (Neural2 16 USD, Studio 160 USD za 1 milion – program je nepoužívá)
  Kniha mívá 300 000 – 600 000 znaků: jedna kniha měsíčně hlasem Kore se obvykle vejde do bezplatného
  milionu; každý další milion znaků stojí asi 30 USD (Wavenet 4 USD). Hlídání útraty: Google Cloud →
  Fakturace → Rozpočty a upozornění.

Když už máte klíč pro Google Cloud Translation:
1. Otevřete https://console.cloud.google.com/apis/library/texttospeech.googleapis.com
   (stejný projekt jako pro překlad) a klikněte na „Povolit“ (Enable).
2. Pole „API klíč“ tady nechte prázdné – použije se klíč Google Cloud Translation.
   Pokud má klíč omezení na vybraná API, přidejte k nim „Cloud Text-to-Speech API“.

Nový klíč:
1. https://console.cloud.google.com → vytvořte projekt (účet s platební kartou, limit zdarma se neúčtuje).
2. Povolte „Cloud Text-to-Speech API“ (odkaz výše).
3. „API a služby“ → „Přihlašovací údaje“ → „Vytvořit přihlašovací údaje“ → „Klíč API“.
4. Klíč vložte sem → Uložit → Otestovat. Ve čtečce vyberte hlas „Google Kore HD“ (nebo jiný HD),
   v okně knihy → Kniha → Audiokniha zvolte Kore, Aoede, Charon nebo Puck (tlačítko ▶ Ukázka hlasu).

KDYŽ TO NEJDE
  „HTTP 403 … Text-to-Speech API has not been used / is disabled“ – API není v projektu povolené (krok 1);
    po povolení počkejte pár minut.
  „HTTP 403 … API_KEY_SERVICE_BLOCKED“ – klíč má omezení bez „Cloud Text-to-Speech API“.
  „HTTP 400 … voice“ – hlas pro tento jazyk není; vyberte jiný.
ODKAZY
  Povolit API: https://console.cloud.google.com/apis/library/texttospeech.googleapis.com
  Ceník: https://cloud.google.com/text-to-speech/pricing
  Hlasy: https://cloud.google.com/text-to-speech/docs/voices""",
}
