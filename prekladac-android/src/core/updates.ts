// Aktualizace aplikace bez instalace APK (expo-updates): texty pro Nastavení → Info.
// Čisté funkce bez telefonu – testují se v Node; samotné stažení je v App.tsx.

export interface RunningInfo {
  isEnabled: boolean;
  isEmbeddedLaunch: boolean;
  createdAt?: Date | null;
}

const two = (n: number) => String(n).padStart(2, '0');

export function formatDate(d: Date): string {
  return `${d.getDate()}. ${d.getMonth() + 1}. ${d.getFullYear()} ${two(d.getHours())}:${two(d.getMinutes())}`;
}

/** Co právě běží: kód z instalace (APK), nebo aktualizace stažená z internetu. */
export function runningLabel(r: RunningInfo): string {
  if (!r.isEnabled) return 'Aktualizace bez APK tu nejsou zapnuté (vývojová verze) – novou verzi nainstalujte z APK.';
  if (r.isEmbeddedLaunch || !r.createdAt) return 'Běží verze z instalace (APK).';
  return `Běží aktualizace z ${formatDate(r.createdAt)} (stažená bez nové instalace).`;
}

/** Výsledek kontroly, srozumitelně. */
export function checkLabel(available: boolean, error?: unknown): string {
  if (error) {
    const msg = String((error as any)?.message ?? error);
    if (/network|internet|timeout|failed to connect|unable to resolve/i.test(msg)) return '⚠ Bez internetu – zkuste to později.';
    return `⚠ Kontrola se nepovedla: ${msg}`;
  }
  return available ? 'Nová verze je k dispozici – stahuji…' : '✓ Máte nejnovější verzi.';
}
