import type { AppLocation } from '../navigation';

export type Section = 'dashboard' | 'rules' | 'sources' | 'activities' | 'settings';

export const SECTIONS: readonly { readonly section: Section; readonly label: string; readonly hash: string }[] = [
  { section: 'dashboard', label: 'Dashboard', hash: '#/' },
  { section: 'rules', label: 'Rules', hash: '#/rules' },
  { section: 'sources', label: 'Sources', hash: '#/sources' },
  { section: 'activities', label: 'Activities', hash: '#/activities' },
  { section: 'settings', label: 'Settings', hash: '#/settings' },
];

/** Which nav segment a page belongs to: editors live under their list. */
export function sectionOf(loc: AppLocation): Section {
  switch (loc.page) {
    case 'rules': case 'rule': return 'rules';
    case 'sources': case 'source': case 'source-crop': return 'sources';
    case 'activities': return 'activities';
    case 'settings': return 'settings';
    default: return 'dashboard';
  }
}

export interface TopBarProps {
  readonly section: Section;
  /** null while no receiver is set up. */
  readonly deviceName: string | null;
  readonly deviceIp: string | null;
}

export function TopBar({ section, deviceName, deviceIp }: TopBarProps) {
  return (
    <header class="topbar surface">
      <div class="topbar__inner">
        <a class="wordmark" href="#/">HomeStage</a>
        <nav class="segmented" aria-label="Main">
          {SECTIONS.map((s) => (
            <a key={s.section} href={s.hash} aria-current={s.section === section ? 'page' : undefined}>{s.label}</a>
          ))}
        </nav>
        <div class={`device${deviceName === null ? ' is-none' : ''}`}>
          <b>{deviceName ?? 'No HomeView'}</b>
          {deviceIp ? <span class="mono">{deviceIp}</span> : null}
        </div>
      </div>
    </header>
  );
}
