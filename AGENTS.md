# Expo HAS CHANGED

Read the exact versioned docs at https://docs.expo.dev/versions/v57.0.0/ before writing any code.

# Historie verzí (průběžně)

- Windows: každou změnu zapiš do `prekladac/assets/changelog.md` pod **Nová verze** (sestavení na GitHubu tam dosadí číslo a datum). Po vydání přejmenuj „Nová verze“ na vydané číslo (např. **1.0.120 (16. 11. 2026)**) a založ novou prázdnou „Nová verze“.
- Android: změny do `prekladac-android/src/core/changelog.ts` k verzi z `app.json`; nová verze = zvýšit `version` a `versionCode` v `app.json` a přidat záznam nahoru (hlídá test).

# Modely AI v počítači – jednotně (přání uživatele, platí i do budoucna)

- Ollama, llama.cpp i každá další služba s modely v počítači mají **stejný systém**: rozbalovací seznam modelů (`✓` stažený, `⬇` ke stažení) + tlačítko **⬇ Stáhnout** (`prekladac/qt_models.py` `ModelPicker`).
- Stahování ukazuje **stejný výpis jako příkazový řádek přímo v Nastavení pod tlačítky služby** (`DownloadConsole`, ne zvláštní okno) – ukáže se při stahování, po úspěšném stažení se zase schová, při chybě zůstane.
- Nový model = jen záznam v `OllamaEngine.RECOMMENDED` / `llama_local.MODELS`; společný seznam skládá `prekladac/local_models.py`. Žádná vlastní okna ani tlačítka stahování pro jednotlivé služby.
