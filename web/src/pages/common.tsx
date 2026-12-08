// What every v3 page shares: props, the save flow with its conflict notice, and small form bits.
import type { ComponentChildren } from 'preact';
import { useState } from 'preact/hooks';
import type { Api, RulesSettings, RulesSettingsResponse, Status } from '../api';
import { Button, Icon, Notice } from '../components/ui';
import type { FieldErrors } from '../formRules';
import type { Frames } from '../frames';
import { saveRulesSettings } from '../saveFlow';

export interface PageCommon {
  readonly api: Api;
  readonly status: Status;
  readonly frames: Frames;
  readonly now: Date;
}

export interface EditorProps extends PageCommon {
  readonly loaded: RulesSettingsResponse;
  readonly onSaved: (next: RulesSettingsResponse) => void;
  readonly onDirtyChange: (dirty: boolean) => void;
  /** Navigate without the unsaved-changes prompt (after a save or a delete). */
  readonly go: (hash: string) => void;
}

/** Turns the latest settings into the settings to save (applies this page's edit to them). */
export type Apply = (base: RulesSettings) => RulesSettings;

export interface EditorSave {
  readonly saving: boolean;
  readonly conflict: RulesSettingsResponse | null;
  readonly problem: string | null;
  /** Server field errors, by dotted path. */
  readonly fields: FieldErrors;
  readonly save: (apply: Apply) => Promise<RulesSettingsResponse | null>;
  readonly dismiss: () => void;
}

const messageOf = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** PUT against the version this page last saw. A 409 moves that version to the latest and keeps the draft. */
export function useEditorSave(api: Api, loaded: RulesSettingsResponse, onSaved: (r: RulesSettingsResponse) => void): EditorSave {
  const [base, setBase] = useState(loaded);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState<RulesSettingsResponse | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [fields, setFields] = useState<FieldErrors>({});

  const save = async (apply: Apply) => {
    setSaving(true);
    setProblem(null);
    setFields({});
    try {
      const out = await saveRulesSettings(api, base, apply(base.settings));
      switch (out.kind) {
        case 'saved':
          setBase(out.response);
          setConflict(null);
          onSaved(out.response);
          return out.response;
        case 'invalid':
          setFields(out.fields);
          return null;
        case 'conflict':
          setBase(out.latest);
          setConflict(out.latest);
          onSaved(out.latest);
          return null;
        case 'source_in_use':
          setProblem(`${out.rules.join(', ')} still ${out.rules.length === 1 ? 'plays' : 'play'} this source.`);
          return null;
      }
    } catch (e) {
      setProblem(messageOf(e));
      return null;
    } finally {
      setSaving(false);
    }
  };

  return { saving, conflict, problem, fields, save, dismiss: () => setConflict(null) };
}

export interface ConflictProps {
  readonly busy: boolean;
  readonly onKeepMine: () => void;
  readonly onDiscardMine: () => void;
}

/** The v2 conflict notice, without the per-field table (v3 saves whole items). */
export function ConflictNotice({ busy, onKeepMine, onDiscardMine }: ConflictProps) {
  return (
    <Notice
      tone="error"
      title="Not saved: settings changed somewhere else"
      actions={
        <>
          <Button small label="Discard my edit" disabled={busy} onClick={onDiscardMine} />
          <Button small primary label="Save my edit" busy={busy} onClick={onKeepMine} />
        </>
      }
    >
      Another tab or device saved after you opened this page. Save again to apply your edit on top of theirs.
    </Notice>
  );
}

export interface DeletedProps {
  readonly noun: 'rule' | 'source';
  readonly busy: boolean;
  readonly onSaveAsNew: () => void;
  readonly onDiscard: () => void;
}

/** After a 409 whose latest settings no longer hold this item: never re-save it under its old id. */
export function DeletedNotice({ noun, busy, onSaveAsNew, onDiscard }: DeletedProps) {
  return (
    <Notice
      tone="error"
      title={`This ${noun} was deleted elsewhere`}
      actions={
        <>
          <Button small label="Discard my edits" disabled={busy} onClick={onDiscard} />
          <Button small primary label={`Save as new ${noun}`} busy={busy} onClick={onSaveAsNew} />
        </>
      }
    >
      Another tab or device deleted it after you opened this page. Save your edits as a new {noun}, or discard them.
    </Notice>
  );
}

export interface SaveBarProps {
  readonly changes: number;
  readonly saving: boolean;
  readonly label: string;
  readonly waiting?: string | null;
  readonly savedAt: string | null;
  readonly onDiscard: () => void;
}

export function SaveBar({ changes, saving, label, waiting = null, savedAt, onDiscard }: SaveBarProps) {
  const status = saving
    ? 'Saving…'
    : changes > 0
      ? <b>{changes} unsaved {changes === 1 ? 'change' : 'changes'}{waiting ? ` · ${waiting}` : ''}</b>
      : savedAt
        ? <span class="ok">{Icon.check()}Saved at {savedAt}</span>
        : 'No unsaved changes';
  return (
    <div class="savebar surface">
      <span class="savebar__status" role="status">{status}</span>
      <button class="btn btn--small" type="button" disabled={changes === 0 || saving} onClick={onDiscard}>Discard</button>
      <button class={`btn btn--primary btn--small${saving ? ' is-busy' : ''}`} type="submit" disabled={changes === 0 || saving || waiting !== null}>
        {label}
      </button>
    </div>
  );
}

/** "2 fields need fixing" summary for client and server errors. */
export function ErrorSummary({ count }: { readonly count: number }) {
  if (count === 0) return null;
  return (
    <Notice tone="error" title={`${count} ${count === 1 ? 'field needs' : 'fields need'} fixing`}>Nothing was saved.</Notice>
  );
}

export function GroupFoot({ id, error, children }: { readonly id?: string; readonly error?: string | null; readonly children?: ComponentChildren }) {
  return error
    ? <p class="group__foot error" id={id}>{Icon.alert()}<span>{error}</span></p>
    : <p class="group__foot" id={id}>{children}</p>;
}
