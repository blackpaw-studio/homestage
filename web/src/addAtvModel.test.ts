import { describe, expect, it } from 'vitest';
import type { FoundAppleTv } from './api';
import { type AddAction, type AddState, initAdd, reduce, selectedFound, stepIndex } from './addAtvModel';

const LIVING: FoundAppleTv = { id: 'AA:01', name: 'Living Room', model: 'Apple TV 4K (gen 2)', ip: '192.0.2.20', companion: true, added: false };
const DEN: FoundAppleTv = { id: 'AA:02', name: 'Den', model: 'Apple TV HD', ip: '192.0.2.21', companion: true, added: true };
const OLD: FoundAppleTv = { id: 'AA:03', name: 'Garage', model: null, ip: '192.0.2.22', companion: false, added: false };
const SAVED = { id: 'living-room', name: 'Living Room' };

const run = (s: AddState, ...actions: AddAction[]): AddState => actions.reduce(reduce, s);
const found = (list: FoundAppleTv[] = [LIVING, DEN]) => run(initAdd('add'), { type: 'scanned', apple_tvs: list });
const atCode1 = (list?: FoundAppleTv[]) =>
  run(found(list), { type: 'toPair' }, { type: 'codeShown', sessionId: 's1', at: 1000 });
const atCode2 = () => run(atCode1(), { type: 'finished', result: { done: false, next: 'companion', device_id: null } });

describe('find', () => {
  it('scans first, then picks the first Apple TV not already added', () => {
    expect(initAdd('add')).toMatchObject({ step: 'find', find: 'scanning' });
    const s = found([DEN, LIVING]);
    expect(s).toMatchObject({ find: 'results', selected: LIVING.id });
    expect(selectedFound(s)).toEqual(LIVING);
  });

  it('keeps added Apple TVs in the list but never selects them', () => {
    const s = found([DEN]);
    expect(s).toMatchObject({ find: 'results', selected: null, apple_tvs: [DEN] });
    expect(reduce(s, { type: 'select', id: DEN.id }).selected).toBeNull();
  });

  it('shows the empty state when nothing answers', () => {
    expect(found([])).toMatchObject({ find: 'empty', selected: null });
  });

  it('adds an Apple TV found by IP and selects it, or says what went wrong', () => {
    const s = run(initAdd('add'), { type: 'scanned', apple_tvs: [] }, { type: 'enterIp' }, { type: 'ipChanged', text: '192.0.2.22' }, { type: 'ipCheckStarted', token: 1 });
    expect(reduce(s, { type: 'ipChecked', token: 1, ip: '192.0.2.22', found: OLD })).toMatchObject({ find: 'results', selected: OLD.id, apple_tvs: [OLD] });
    expect(reduce(s, { type: 'ipChecked', token: 1, ip: '192.0.2.22', found: null }).ipError).toMatch(/Nothing answered at 192\.0\.2\.22/);
    expect(reduce(s, { type: 'ipChecked', token: 1, ip: '192.0.2.21', found: DEN })).toMatchObject({
      selected: null, ipError: expect.stringMatching(/Den is already added/),
    });
  });

  it('goes to the two-code plan with the picked Apple TV', () => {
    const s = reduce(found(), { type: 'toPair' });
    expect(s).toMatchObject({ step: 'pair', target: { device: LIVING.id, name: 'Living Room', companion: true } });
    expect(stepIndex(s)).toBe(1);
  });
});

describe('IP check in flight', () => {
  const ipForm = () => run(initAdd('add'), { type: 'scanned', apple_tvs: [] }, { type: 'enterIp' }, { type: 'ipChanged', text: '192.0.2.22' });
  const checking = (token = 1) => reduce(ipForm(), { type: 'ipCheckStarted', token });
  const answer = (token = 1): AddAction => ({ type: 'ipChecked', token, ip: '192.0.2.22', found: OLD });

  it('is busy from start until the answer or error arrives', () => {
    expect(ipForm().ipCheck).toBeNull();
    expect(checking().ipCheck).toBe(1);
    expect(reduce(checking(), answer()).ipCheck).toBeNull();
    const failedState = reduce(checking(), { type: 'ipCheckFailed', token: 1, code: 'network' });
    expect(failedState.ipCheck).toBeNull();
    expect(failedState.error).not.toBeNull();
  });

  it('ignores a second start while one is in flight', () => {
    expect(reduce(checking(1), { type: 'ipCheckStarted', token: 2 }).ipCheck).toBe(1);
  });

  it.each([
    ['the field changed', { type: 'ipChanged', text: '192.0.2.23' } as AddAction],
    ['Back was pressed', { type: 'back' } as AddAction],
    ['a rescan started', { type: 'scanStarted' } as AddAction],
  ])('drops a late answer after %s', (_n, action) => {
    const s = run(checking(), action);
    expect(s.ipCheck).toBeNull();
    expect(reduce(s, answer())).toEqual(s);
  });

  it('drops an answer from an older check once a newer one began', () => {
    const s = run(checking(1), { type: 'ipChanged', text: '192.0.2.23' }, { type: 'ipCheckStarted', token: 2 });
    expect(reduce(s, answer(1))).toEqual(s);
    expect(reduce(s, answer(2)).find).toBe('results');
  });

  it.each([
    ['the field changed', { type: 'ipChanged', text: '192.0.2.23' } as AddAction],
    ['Back was pressed', { type: 'back' } as AddAction],
  ])('drops a late error after %s', (_n, action) => {
    const s = run(checking(), action);
    expect(reduce(s, { type: 'ipCheckFailed', token: 1, code: 'network' })).toEqual(s);
  });
});

describe('two codes', () => {
  it('shows Code 1, then Code 2 after the AirPlay code is accepted, keeping the session', () => {
    const one = atCode1();
    expect(one).toMatchObject({ step: 'code1', code: 'pin', sessionId: 's1', codeShownAt: 1000 });
    const two = atCode2();
    expect(two).toMatchObject({ step: 'code2', code: 'starting', sessionId: 's1', pin: '' });
    expect(stepIndex(two)).toBe(2);
    expect(reduce(two, { type: 'codeShown', sessionId: 's1', at: 5000 })).toMatchObject({ step: 'code2', code: 'pin', codeShownAt: 5000 });
  });

  it('keeps only four digits, and takes none after a wrong code until a new one shows', () => {
    expect(reduce(atCode1(), { type: 'pinChanged', pin: '12a345' }).pin).toBe('1234');
    const wrong = run(atCode1(), { type: 'pinChanged', pin: '1234' }, { type: 'failed', code: 'pin_mismatch' });
    expect(reduce(wrong, { type: 'pinChanged', pin: '5' })).toMatchObject({ code: 'wrong', pin: '1234' });
    expect(reduce(wrong, { type: 'codeShown', sessionId: 's1', at: 2000 })).toMatchObject({ code: 'pin', pin: '' });
  });

  it('finishes with both codes, paired for the app list', () => {
    const s = run(atCode2(), { type: 'codeShown', sessionId: 's1', at: 5000 },
      { type: 'finished', result: { done: true, next: null, device_id: 'living-room' } });
    expect(s).toMatchObject({ step: 'done', deviceId: 'living-room', appList: true });
    expect(stepIndex(s)).toBe(3);
  });

  it('skips Code 2: saved for what is playing, without the app list', () => {
    const s = reduce(atCode2(), { type: 'finished', result: { done: true, next: null, device_id: 'living-room' }, skipped: true });
    expect(s).toMatchObject({ step: 'done', deviceId: 'living-room', appList: false });
  });

  it('is done after Code 1 for an Apple TV without Companion', () => {
    const s = reduce(atCode1([OLD]), { type: 'finished', result: { done: true, next: null, device_id: 'garage' } });
    expect(s).toMatchObject({ step: 'done', appList: false });
  });

  it('marks a wrong code and keeps the step; the AirPlay code still counts on Code 2', () => {
    expect(reduce(atCode1(), { type: 'failed', code: 'pin_mismatch' })).toMatchObject({ step: 'code1', code: 'wrong' });
    expect(reduce(atCode2(), { type: 'failed', code: 'pin_mismatch' })).toMatchObject({ step: 'code2', code: 'wrong', sessionId: 's1' });
  });

  it('starts over from the plan when the session expires, since nothing was saved', () => {
    for (const s of [atCode1(), atCode2()]) {
      expect(reduce(s, { type: 'failed', code: 'expired' })).toMatchObject({ step: 'pair', code: 'expired', sessionId: null, pin: '' });
    }
  });

  it('says another pairing is running, and lets you try again', () => {
    const busy = run(found(), { type: 'toPair' }, { type: 'failed', code: 'busy' });
    expect(busy).toMatchObject({ step: 'pair', busy: true, error: null });
    expect(reduce(busy, { type: 'retry' }).busy).toBe(false);
  });

  it('stops asking for Code 2 after the request fails, until you ask again', () => {
    for (const code of ['unreachable', 'busy']) {
      const s = reduce(atCode2(), { type: 'failed', code });
      expect(s).toMatchObject({ step: 'code2', code: 'ready' });
    }
  });

  it('turns other failures into a titled error without leaving the step', () => {
    const s = reduce(atCode1(), { type: 'failed', code: 'unreachable' });
    expect(s.step).toBe('code1');
    expect(s.error?.title).toMatch(/Living Room/);
    expect(reduce(s, { type: 'pinChanged', pin: '1' }).error).not.toBeNull();
    expect(reduce(found(), { type: 'failed', code: 'too_many' }).error?.title).toMatch(/5 Apple TVs/);
  });

  it('goes back from the plan to the list and from a code to the plan', () => {
    expect(reduce(reduce(found(), { type: 'toPair' }), { type: 'back' })).toMatchObject({ step: 'find', find: 'results' });
    expect(reduce(atCode1(), { type: 'back' })).toMatchObject({ step: 'pair', code: 'ready', sessionId: null });
  });
});

describe('re-pair and the app list alone', () => {
  it('re-pair starts at the plan for the saved Apple TV', () => {
    const s = initAdd('repair', SAVED);
    expect(s).toMatchObject({ mode: 'repair', step: 'pair', target: { device: 'living-room', name: 'Living Room', companion: true } });
  });

  it('Pair app list starts at Code 2 and stays there when its code expires', () => {
    const s = initAdd('companion', SAVED);
    expect(s).toMatchObject({ mode: 'companion', step: 'code2', code: 'starting' });
    const shown = reduce(s, { type: 'codeShown', sessionId: 's9', at: 0 });
    expect(reduce(shown, { type: 'failed', code: 'expired' })).toMatchObject({ step: 'code2', code: 'expired', sessionId: null });
    expect(reduce(shown, { type: 'finished', result: { done: true, next: null, device_id: 'living-room' } }))
      .toMatchObject({ step: 'done', appList: true });
  });

  it('falls back to adding when there is no saved Apple TV to re-pair', () => {
    expect(initAdd('repair', null)).toMatchObject({ mode: 'add', step: 'find' });
  });
});
