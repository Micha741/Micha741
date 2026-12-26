#!/usr/bin/env bash
# Trénink vlastního hlasu Piper v tomto počítači (Windows → WSL Ubuntu, grafika NVIDIA).
# Spouští ho Překladač (Nastavení → Součásti → Vlastní hlas → Trénovat v tomto počítači).
#
#   bash trenovat_hlas.sh --system              # jednou jako root: balíčky Ubuntu (espeak-ng, překladač C…)
#   bash trenovat_hlas.sh SLOŽKA                # instalace (jen poprvé) + trénink; po přerušení pokračuje
#   bash trenovat_hlas.sh SLOŽKA --export       # hlas z dosavadního průběhu (ukázka kdykoli, i během tréninku)
#   bash trenovat_hlas.sh SLOŽKA --znovu        # začít znovu od Jirky (smaže průběh)
#   nové nahrávky (např. lepší mikrofon) → trénink naváže na dosavadní vlastní hlas (ne od Jirky)
#   volitelně: --epochy 1500   --davka 8
#
# SLOŽKA (cesta ve WSL, např. /mnt/c/Users/…/trenink_hlasu/muj_hlas) obsahuje ZIP ze studia.
# Hotový hlas se uloží do SLOŽKA/hotovo/ (jméno.onnx + jméno.onnx.json) a Překladač ho načte.
set -euo pipefail
export PATH="$PATH:/usr/lib/wsl/lib"  # nvidia-smi ve WSL (Ubuntu i Debian)
export PIP_RETRIES=20 PIP_DEFAULT_TIMEOUT=120  # velké balíčky (PyTorch): při výpadku spojení zkoušet déle

if [[ "${1:-}" == "--system" ]]; then
  if command -v espeak-ng > /dev/null && command -v cmake > /dev/null && command -v git > /dev/null \
      && python3 -c "import venv, ensurepip" 2> /dev/null; then
    exit 0  # už nainstalováno
  fi
  echo "== Instaluji balíčky Linuxu (jen poprvé, 5–15 minut – průběh se vypisuje) =="
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y espeak-ng build-essential cmake ninja-build git curl ca-certificates python3 python3-venv python3-dev python3-pip unzip
  echo "✓ Balíčky Linuxu jsou nainstalované."
  exit 0
fi

SLOZKA="${1:?Chybí složka s nahrávkami (ZIP ze studia).}"
shift
EPOCHY=2000
DAVKA=""
MODE=trenink
while [[ $# -gt 0 ]]; do
  case "$1" in
    --export) MODE=export ;;
    --zaloha) MODE=zaloha ;;
    --znovu) MODE=znovu ;;
    --epochy) EPOCHY="$2"; shift ;;
    --davka) DAVKA="$2"; shift ;;
    *) echo "Neznámá volba: $1"; exit 2 ;;
  esac
  shift
done

HOME_T="$HOME/piper-trenink"          # rychlý disk Linuxu: instalace, data, průběh
# trénink smí běžet jen jednou (ruční spuštění + automatická úloha po restartu by se pobily o grafiku)
if [[ "$MODE" != "export" && "$MODE" != "zaloha" ]]; then
  mkdir -p "$HOME_T"
  exec 9> "$HOME_T/.zamek"
  if ! flock -n 9; then
    echo "ℹ Trénink už běží v jiném okně – druhý se nespouští. Ukázka: přidejte --export."
    exit 0
  fi
fi
VENV="$HOME_T/venv"
REPO="$HOME_T/piper1-gpl"
# Piper od verze 1.9 přesunul kód do složky piper_tts (piper jen jako dočasný alias) – skript a sešit počítají
# s uspořádáním do verze 1.8, proto pevná verze (trénování z Jirky funguje stejně)
PIPER_REF="v1.8.0"
mkdir -p "$HOME_T" "$SLOZKA/hotovo"
LOG="$SLOZKA/trenink.log"

if ! command -v nvidia-smi > /dev/null 2>&1; then
  echo "⚠ Grafická karta NVIDIA není ve WSL vidět (nvidia-smi chybí)."
  echo "  Nainstalujte ve Windows aktuální ovladač NVIDIA (GeForce Experience nebo nvidia.com) a restartujte počítač."
  exit 1
fi
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

# ---------------------------------------------------------------- instalace (jen poprvé, asi 10 minut)
if [[ ! -f "$HOME_T/.hotovo-instalace" ]]; then
  echo "== Instalace trénování Piper (jen poprvé, asi 10 minut) =="
  for p in espeak-ng cmake git; do
    command -v "$p" > /dev/null || { echo "⚠ Chybí $p – spusťte nejdřív: bash trenovat_hlas.sh --system (jako root)"; exit 1; }
  done
  if ! getent hosts pypi.org > /dev/null; then
    echo "⚠ Linux (WSL) nemá připojení k internetu (nefunguje DNS). Návod: v Debianu"
    echo "  echo 'nameserver 8.8.8.8' | sudo tee /etc/resolv.conf   a zkuste to znovu."
    exit 1
  fi
  python3 -m venv "$VENV"
  # shellcheck disable=SC1091
  source "$VENV/bin/activate"
  pip install -q --upgrade 'pip>=25.1' wheel
  echo "Stahuji Piper…"
  [[ -d "$REPO/.git" ]] || { rm -rf "$REPO"; git clone -q https://github.com/OHF-Voice/piper1-gpl.git "$REPO"; }
  cd "$REPO"
  # vždy ověřená verze – i když se dřív stáhla novější (piper_tts), kterou skript neumí
  git fetch -q --tags origin || true
  git checkout -q -f "$PIPER_REF" && git clean -q -fdx src \
    || { echo "❌ Nepodařilo se připravit Piper $PIPER_REF – smažte složku $REPO a spusťte příkaz znovu."; exit 1; }
  echo "Stahuji PyTorch a knihovny (asi 3–4 GB) – průběh se vypisuje:"
  for pokus in 1 2 3 4 5 6; do  # stažené balíčky zůstávají v mezipaměti, další pokus naváže
    pip install --resume-retries 30 -e '.[train]' 2>&1 \
      | grep --line-buffered -E 'Collecting|Downloading|Installing|Successfully|ERROR|error|interrupted' || true
    python3 -c 'import torch, lightning' 2>/dev/null && break
    echo "⚠ Stahování se přerušilo (pokus $pokus z 6) – za 20 s zkusím znovu…"
    sleep 20
  done
  python3 -c 'import torch, lightning' 2>/dev/null || { echo "❌ Instalace knihoven se nepovedla – spusťte příkaz znovu (naváže)."; exit 1; }
  echo "Sestavuji součásti…"
  ./build_monotonic_align.sh > "$HOME_T/build.log" 2>&1
  pip install -q scikit-build && python3 setup.py build_ext --inplace >> "$HOME_T/build.log" 2>&1 || true
  python3 - <<'PY'
# espeakbridge (převod textu na hlásky): když se nesestavil, vezme se hotový z oficiálního balíčku Piper
import glob, os, re, shutil, subprocess, sys, tempfile, zipfile
src = os.path.join(os.getcwd(), 'src', 'piper')
if not glob.glob(src + '/espeakbridge*.so'):
    ver = re.search(r'version="([^"]+)"', open('setup.py', encoding='utf-8').read())
    pkg = 'piper-tts==' + ver.group(1) if ver else 'piper-tts'
    tmp = tempfile.mkdtemp()
    subprocess.run([sys.executable, '-m', 'pip', 'download', pkg, '--no-deps', '-q', '-d', tmp], check=True)
    z = zipfile.ZipFile(glob.glob(tmp + '/piper_tts-*.whl')[0])
    for n in z.namelist():
        if n.startswith('piper/espeakbridge') or n.startswith('piper/espeak-ng-data/'):
            z.extract(n, tmp + '/x')
    shutil.copy(glob.glob(tmp + '/x/piper/espeakbridge*.so')[0], src)
    shutil.rmtree(src + '/espeak-ng-data', ignore_errors=True)
    shutil.copytree(tmp + '/x/piper/espeak-ng-data', src + '/espeak-ng-data')
PY
  python3 -c "
import torch
from piper.phonemize_espeak import EspeakPhonemizer
assert torch.cuda.is_available(), 'PyTorch nevidí grafiku NVIDIA'
print('✓ Instalace hotová:', torch.cuda.get_device_name(0), '·', EspeakPhonemizer().phonemize('cs', 'Dobrý den.')[0][:6])
"
  pip install -q piper-tts huggingface_hub
  touch "$HOME_T/.hotovo-instalace"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"
cd "$HOME_T"

# ---------------------------------------------------------------- oprava Piper (každé spuštění, neškodí opakovaně)
python3 - "$REPO" <<'PY'
# Oprava piper1-gpl: ModelCheckpoint(monitor="val_mos") shodí trénink, když se hodnocení MOS nenačte
# (MisconfigurationException po 1. epoše). Kontrolní bod podle val_mos se vypustí, ostatní zůstanou.
import re, sys
p = sys.argv[1] + '/src/piper/train/__main__.py'
s = open(p, encoding='utf-8').read()
n = re.sub(r'\n[ \t]*ModelCheckpoint\(\s*monitor="val_mos",.*?\n[ \t]*\),', '', s, flags=re.S)
if n != s:
    open(p, 'w', encoding='utf-8').write(n)
    print('✓ Oprava Piper: kontrolní bod podle val_mos vypnut')
# PyTorch 2.16 odstranil torch.jit.script (AttributeError při startu tréninku). Piper ho má jen jako zrychlení
# jedné funkce – bez něj trénuje stejně.
p = sys.argv[1] + '/src/piper/train/vits/commons.py'
s = open(p, encoding='utf-8').read()
n = re.sub(r'^@torch\.jit\.script[ \t]*\n', '', s, flags=re.M)
if n != s:
    open(p, 'w', encoding='utf-8').write(n)
    print('✓ Oprava Piper: torch.jit.script vypuštěn (nový PyTorch ho nemá)')
# Nový PyTorch (od 2.9) ukládá ONNX přes torch.export a s modelem Piper spadne (assert v rational_quadratic_spline);
# osvědčená cesta přes TorchScript v něm pořád je – vyzkoušeno s PyTorch 2.16.
p = sys.argv[1] + '/src/piper/train/export_onnx.py'
s = open(p, encoding='utf-8').read()
if 'dynamo=' not in s:
    n = s.replace('opset_version=OPSET_VERSION,', 'opset_version=OPSET_VERSION,\n        dynamo=False,', 1)
    if n != s:
        open(p, 'w', encoding='utf-8').write(n)
        print('✓ Oprava Piper: export hlasu osvědčenou cestou')
PY
MOS=()
grep -q "mos_metric" "$REPO/src/piper/train/vits/lightning.py" && MOS=(--model.mos_metric none)  # bez stahování UTMOS

# ---------------------------------------------------------------- data: všechny ZIPy ve složce → jeden vstup
VOICE=$(python3 - "$SLOZKA" "$HOME_T/data" <<'PY'
import glob, hashlib, os, shutil, sys, wave, zipfile
src, out = sys.argv[1], sys.argv[2]
# Příliš dlouhá věta (odstavec, omylem spojené řádky) potřebuje v Piperu paměť grafiky rostoucí s druhou mocninou
# délky – i jedna taková shodí trénink s „CUDA out of memory“ při jakékoli dávce. Piper se učí z vět do ~15 s.
MAX_ZNAKU, MAX_SEKUND = 400, 25.0
long_ones = []


def seconds(path):
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:  # noqa: BLE001 – nečitelný WAV posoudí Piper sám
        return 0.0

zips = sorted(glob.glob(src + '/*.zip'), key=os.path.getmtime)
if not zips:
    sys.exit('Ve složce není žádný ZIP s nahrávkami – v Překladači ho vytvoří tlačítko Trénovat v tomto počítači.')
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out + '/wavs')
lines, seen, names = [], set(), []
audio = hashlib.sha1()  # otisk i podle zvuku: stejné věty přenahrané lepším mikrofonem = nová data
# nejnovější ZIP první: u stejné věty vyhraje novější nahrávka (přenahráno lepším mikrofonem)
for k, z in enumerate(reversed(zips)):
    tmp = f'{out}/_zip{k}'
    zipfile.ZipFile(z).extractall(tmp)
    for meta in glob.glob(tmp + '/*/metadata.csv'):
        base = os.path.dirname(meta)
        for line in open(meta, encoding='utf-8'):
            wav, _, text = line.rstrip('\n').partition('|')
            # Piper čte metadata.csv jako CSV: rovná uvozovka na začátku věty (přímá řeč) slepí všechny řádky až
            # po další uvozovku do jedné obří „věty“ (tisíce hlásek → CUDA out of memory i s dávkou 2)
            text = ' '.join(text.replace('"', '').replace('|', ' ').split())
            if not text or text.lower() in seen or not os.path.isfile(f'{base}/wavs/{wav}'):
                continue
            seen.add(text.lower())
            dur = seconds(f'{base}/wavs/{wav}')
            if len(text) > MAX_ZNAKU or dur > MAX_SEKUND:
                long_ones.append(f'   {wav}: {len(text)} znaků, {dur:.0f} s – „{text[:50]}…“')
                continue
            new = f'{len(lines) + 1:05d}.wav'
            shutil.copy(f'{base}/wavs/{wav}', f'{out}/wavs/{new}')
            audio.update(open(f'{out}/wavs/{new}', 'rb').read())
            lines.append(f'{new}|{text}')
        names.append(os.path.basename(base))
    shutil.rmtree(tmp)
body = '\n'.join(lines) + '\n'
open(out + '/metadata.csv', 'w', encoding='utf-8').write(body)
open(out + '/otisk', 'w').write(hashlib.sha1(body.encode() + audio.digest()).hexdigest())
open(out + '/otisk-stary', 'w').write(hashlib.sha1(body.encode()).hexdigest())  # dřívější otisk (jen text)
voice = names[0] if names else 'muj_hlas'
if long_ones:
    print(f'⚠ Vynechávám {len(long_ones)} příliš dlouhých nahrávek (víc než {MAX_ZNAKU} znaků nebo {MAX_SEKUND:.0f} s) – '
          'grafice by na ně nestačila paměť. V Nahrávacím studiu je rozdělte na kratší věty a nahrajte znovu:',
          file=sys.stderr)
    print('\n'.join(long_ones[:20]) + ('\n   …' if len(long_ones) > 20 else ''), file=sys.stderr)
longest = max((len(l.partition('|')[2]) for l in lines), default=0)
print(f'ZIPů: {len(zips)} · hlas: {voice} · vět: {len(lines)} · nejdelší věta: {longest} znaků', file=sys.stderr)
print(voice)
PY
)
WORK="$HOME_T/prace/$VOICE"
mkdir -p "$WORK"

export_voice() {
  local ck="" c
  for c in $(ls -t "$WORK"/lightning_logs/*/checkpoints/*.ckpt 2>/dev/null || true); do
    if python3 -c "import sys, zipfile; sys.exit(0 if zipfile.is_zipfile(sys.argv[1]) else 1)" "$c"; then
      ck="$c"; break
    fi
    echo "⚠ Poškozený uložený průběh – zkouším starší: $c"
  done
  if [[ -z "$ck" ]]; then
    echo "⚠ Zatím není uložený žádný průběh – nechte trénink běžet aspoň jednu epochu."
    return 1
  fi
  echo "== Export hlasu z: $ck =="
  python3 -m piper.train.export_onnx --checkpoint "$ck" --output-file "$SLOZKA/hotovo/$VOICE.onnx"
  cp "$WORK/$VOICE.onnx.json" "$SLOZKA/hotovo/$VOICE.onnx.json"
  python3 - "$SLOZKA/hotovo/$VOICE.onnx.json" "$VOICE" <<'PY'
import json, sys
p, name = sys.argv[1], sys.argv[2]
c = json.load(open(p, encoding='utf-8'))
c['dataset'] = name
json.dump(c, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
PY
  echo "✓ Hlas uložen: $SLOZKA/hotovo/$VOICE.onnx"
  # ukázka: Python API Piperu (příkaz „piper“ se mezi verzemi měnil); chyba se vypíše, hlas je i bez ukázky hotový
  rm -f "$SLOZKA/hotovo/ukazka.wav"
  if python3 - "$SLOZKA/hotovo/$VOICE.onnx" "$SLOZKA/hotovo/ukazka.wav" > "$HOME_T/ukazka.log" 2>&1 <<'PY'
import sys, wave
model, out = sys.argv[1], sys.argv[2]
text = "Dobrý den, tohle je můj vlastní hlas v Překladači."
try:
    from piper_tts import PiperVoice  # Piper 1.9+
except ImportError:
    from piper import PiperVoice
voice = PiperVoice.load(model)
with wave.open(out, "wb") as w:
    if hasattr(voice, "synthesize_wav"):
        voice.synthesize_wav(text, w)
    else:  # starší Piper
        voice.synthesize(text, w)
PY
  then
    echo "✓ Ukázka: $SLOZKA/hotovo/ukazka.wav"
  elif echo "Dobrý den, tohle je můj vlastní hlas v Překladači." | python3 -m piper -m "$SLOZKA/hotovo/$VOICE.onnx" \
      -f "$SLOZKA/hotovo/ukazka.wav" >> "$HOME_T/ukazka.log" 2>&1 && [[ -s "$SLOZKA/hotovo/ukazka.wav" ]]; then
    echo "✓ Ukázka: $SLOZKA/hotovo/ukazka.wav"
  else
    echo "⚠ Ukázku se nepodařilo vytvořit (hlas je ale hotový – poslechněte si ho přímo v Překladači). Důvod:"
    tail -n 4 "$HOME_T/ukazka.log" | sed 's/^/    /'
  fi
  echo "  V Překladači klikněte na „📥 Načíst natrénovaný hlas“."
}

# ---------------------------------------------------------------- záloha průběhu (přenos na jiný počítač)
newest_ckpt() {
  local c
  for c in $(ls -t "$WORK"/lightning_logs/*/checkpoints/*.ckpt 2>/dev/null || true); do
    if python3 -c "import sys, zipfile; sys.exit(0 if zipfile.is_zipfile(sys.argv[1]) else 1)" "$c"; then
      echo "$c"; return 0
    fi
  done
  return 1
}

if [[ "$MODE" == "zaloha" ]]; then
  CK=$(newest_ckpt) || { echo "⚠ Zatím není uložený žádný průběh."; exit 1; }
  mkdir -p "$SLOZKA/zaloha"
  echo "== Zálohuji průběh: $CK =="
  cp "$CK" "$SLOZKA/zaloha/posledni.ckpt.part" && mv "$SLOZKA/zaloha/posledni.ckpt.part" "$SLOZKA/zaloha/posledni.ckpt"
  cp "$WORK/otisk" "$SLOZKA/zaloha/otisk" 2>/dev/null || true
  cp "$WORK/$VOICE.onnx.json" "$SLOZKA/zaloha/" 2>/dev/null || true
  [[ -f "$HOME_T/jirka-start.ckpt" && ! -f "$SLOZKA/jirka-start.ckpt" ]] && cp "$HOME_T/jirka-start.ckpt" "$SLOZKA/"
  echo "✓ Záloha je ve složce $SLOZKA/zaloha (ve Windows C:\\HlasTrenink\\zaloha)."
  echo "  Na novém počítači dejte celou složku HlasTrenink (ZIP, zaloha, jirka-start.ckpt) na stejné místo a spusťte trénink – naváže."
  exit 0
fi

# nový počítač: průběh ze zálohy (C:\HlasTrenink\zaloha) → pokračovat, kde se skončilo
if ! newest_ckpt > /dev/null && [[ -f "$SLOZKA/zaloha/posledni.ckpt" ]]; then
  echo "== Obnovuji průběh ze zálohy (složka zaloha) =="
  mkdir -p "$WORK/lightning_logs/version_0/checkpoints"
  cp "$SLOZKA/zaloha/posledni.ckpt" "$WORK/lightning_logs/version_0/checkpoints/last.ckpt"
  [[ -f "$SLOZKA/zaloha/otisk" ]] && cp "$SLOZKA/zaloha/otisk" "$WORK/otisk"
  cp "$SLOZKA/zaloha/"*.onnx.json "$WORK/" 2>/dev/null || true
fi

if [[ "$MODE" == "export" ]]; then
  export_voice
  exit $?
fi

# ---------------------------------------------------------------- výchozí hlas Jirka (stáhne se jen jednou)
JIRKA="$HOME_T/jirka-start.ckpt"
if [[ ! -f "$JIRKA" ]]; then
  echo "== Stahuji výchozí hlas Jirka (849 MB, jen jednou; při přerušení stačí spustit znovu – naváže) =="
  if ls "$SLOZKA"/jirka-start.ckpt > /dev/null 2>&1; then  # kopie z Google Disku (Colab) ve složce s nahrávkami
    cp "$SLOZKA/jirka-start.ckpt" "$JIRKA.part"
  else
    CK='cs/cs_CZ/jirka/medium/epoch%3D2099-step%3D92400.ckpt'
    for URL in "https://huggingface.co/datasets/rhasspy/piper-checkpoints/resolve/main/$CK" \
               "https://huggingface.co/rhasspy/piper-checkpoints/resolve/main/$CK"; do
      curl -fL -C - --retry 20 --retry-delay 5 --retry-all-errors -o "$JIRKA.part" "$URL" && break
    done
  fi
  SIZE=$(stat -c %s "$JIRKA.part" 2>/dev/null || echo 0)
  if (( SIZE < 800000000 )); then
    echo "❌ Jirka se nestáhl celý ($SIZE B). Spusťte příkaz znovu – stahování naváže."
    exit 1
  fi
  mv "$JIRKA.part" "$JIRKA"
fi

# --znovu → začít od Jirky (průběh se smaže)
# nové nahrávky (jiný otisk dat, např. přenahráno lepším mikrofonem) → dosavadní vlastní hlas se vezme jako výchozí
# místo Jirky: barvu hlasu už umí, z čistých nahrávek se doučí (šum zmizí) – rychleji než znovu od Jirky
NAVAZAT="$HOME_T/predchozi-hlas.ckpt"
# průběh z dřívější verze skriptu (otisk jen podle textu vět) se stejnými daty – jen převzít nový otisk
if [[ -f "$WORK/otisk" ]] && cmp -s "$WORK/otisk" "$HOME_T/data/otisk-stary"; then
  cp "$HOME_T/data/otisk" "$WORK/otisk"
fi
if [[ "$MODE" == "znovu" ]]; then
  echo "== Začínám znovu od Jirky (--znovu) =="
  rm -rf "$WORK/lightning_logs" "$HOME_T/cache" "$NAVAZAT"
elif [[ -f "$WORK/otisk" ]] && ! cmp -s "$WORK/otisk" "$HOME_T/data/otisk"; then
  if PREV=$(newest_ckpt); then
    echo "== Nové nahrávky – navazuji na dosavadní vlastní hlas (ne od Jirky) =="
    cp "$PREV" "$NAVAZAT.part" && mv "$NAVAZAT.part" "$NAVAZAT"
    mkdir -p "$SLOZKA/zaloha"  # starý hlas pro jistotu i do složky s nahrávkami (návrat: přejmenovat zpět)
    cp "$NAVAZAT" "$SLOZKA/zaloha/pred-novymi-nahravkami.ckpt" 2>/dev/null || true
  else
    echo "== Nové nahrávky – zatím žádný vlastní průběh, začínám od Jirky =="
  fi
  rm -rf "$WORK/lightning_logs" "$HOME_T/cache"
fi
cp "$HOME_T/data/otisk" "$WORK/otisk"

if [[ -z "$DAVKA" ]]; then  # podle paměti grafiky: 8 GB → 8 (víc se nevejde a Windows by půjčoval pomalou RAM), 12 GB → 16
  MEM=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1)
  # 8 GB: dávka 6 – ve WSL si část paměti grafiky bere i Windows a s 8 docházela
  if (( MEM >= 11000 )); then DAVKA=16; elif (( MEM >= 7500 )); then DAVKA=6; else DAVKA=4; fi
fi

unset PYTORCH_CUDA_ALLOC_CONF  # expandable_segments ve WSL nefunguje („cuMemSetAccess … Failed to create GPU mapping“)
WORKERS=2  # víc pomocníků zahltí starší procesor a RAM a Windows pak „zamrzne“
MEMKB=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if (( MEMKB < 5500000 )); then  # Linux (WSL) má méně než ~5 GB RAM → jeden pomocník, ať trénink nedojde paměť
  WORKERS=1
  echo "ℹ Málo paměti pro Linux ($(( MEMKB / 1024 )) MB) – data chystá jen jeden pomocník (o něco pomalejší)."
fi
echo "Epoch $EPOCHY. Průběh epochy se ukazuje živě (první epocha může trvat i 10 minut)."
echo "Přerušit: jednou Ctrl+C UPROSTŘED epochy (ne hned po řádku 100 %, to se ukládá). Příště se pokračuje."
echo "Ukázku hlasu si můžete kdykoli udělat v Překladači tlačítkem „🔊 Ukázka z průběhu“."
while true; do
  LAST=""
  # nejnovější nepoškozený průběh: last.ckpt (každá epocha), jinak nejlepší z kontrol (každá 5. epocha)
  for ck in $(ls -t "$WORK"/lightning_logs/*/checkpoints/*.ckpt 2>/dev/null || true); do
    # poškozený průběh (přerušeno Ctrl+C / restartem při ukládání) se přeskočí
    if python3 -c "import sys, zipfile; sys.exit(0 if zipfile.is_zipfile(sys.argv[1]) else 1)" "$ck"; then
      LAST="$ck"; break
    fi
    echo "⚠ Poškozený uložený průběh (přerušeno při ukládání) – přeskakuji: $ck"
    mv "$ck" "$ck.poskozeny"
  done
  if [[ -n "$LAST" ]]; then
    echo "== Pokračuji z: $LAST (dávka $DAVKA) =="
    START=(--ckpt_path "$LAST")
  elif [[ -f "$NAVAZAT" ]]; then
    echo "== Začínám z dosavadního vlastního hlasu, učím se z nových nahrávek (dávka $DAVKA) =="
    START=(--model.warmstart_ckpt "$NAVAZAT")
  else
    echo "== Začínám z hlasu Jirka (dávka $DAVKA) =="
    START=(--model.warmstart_ckpt "$JIRKA")
  fi
  set +e
  nice -n 15 python3 -m piper.train fit \
    --data.voice_name "$VOICE" --data.csv_path "$HOME_T/data/metadata.csv" --data.audio_dir "$HOME_T/data/wavs" \
    --model.sample_rate 22050 --data.espeak_voice cs --data.cache_dir "$HOME_T/cache" \
    --data.config_path "$WORK/$VOICE.onnx.json" --data.batch_size "$DAVKA" \
    --trainer.max_epochs "$EPOCHY" --trainer.default_root_dir "$WORK" "${START[@]}" "${MOS[@]}" \
    --data.num_workers "$WORKERS" --trainer.check_val_every_n_epoch 5 2>&1 \
    | tee "$LOG"
  RC=${PIPESTATUS[0]}
  set -e
  if grep -qi "out of memory" "$LOG" && (( DAVKA > 2 )); then
    DAVKA=$(( DAVKA > 8 ? 8 : (DAVKA + 1) / 2 ))
    echo "⚠ Grafice došla paměť – zkouším znovu s menší dávkou ($DAVKA)."
    continue
  fi
  if grep -qi "out of memory" "$LOG"; then
    echo "❌ Grafice došla paměť i s nejmenší dávkou. Zavřete programy, které grafiku používají (hry, prohlížeč"
    echo "   s videem, Překladač s Ollamou nebo kreslením) a spusťte příkaz znovu – naváže. Případně: --davka 2"
  fi
  break
done
if [[ $RC -ne 0 ]]; then
  echo "❌ Trénink skončil chybou (kód $RC). Konec výpisu (celý v trenink.log):"
  tail -n 30 "$LOG"
  exit $RC
fi
echo "✓ Trénink doběhl ($EPOCHY epoch)."
export_voice
