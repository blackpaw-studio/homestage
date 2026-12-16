import { describe, expect, it } from 'vitest';
import type { FoundReceiver, NetworkInfo, ReceiverInfo } from './api';
import {
  CLIENT_NAME_MAX,
  DEFAULT_CLIENT_NAME,
  codeExpiresIn,
  countdownLeft,
  deviceKind,
  groupReceivers,
  initWizard,
  pairingName,
  reduce,
  stepIndex,
  type WizardAction,
  type WizardState,
} from './setupModel';

const LIVING: FoundReceiver = { id: 'A', name: 'Living Room', model: 'HomeAccessory17,1', ip: '192.0.2.226', homeview: true };
const KITCHEN: FoundReceiver = { id: 'B', name: 'Kitchen', model: 'HomeAccessory17,1', ip: '192.0.2.227', homeview: true };
const DEN: FoundReceiver = { id: 'C', name: 'Den', model: 'AppleTV14,1', ip: '192.0.2.31', homeview: false };
const TWO: NetworkInfo = {
  addresses: [{ ip: '192.0.2.15', interface: 'eth0', same_network: true }, { ip: '198.51.100.10', interface: 'eth1', same_network: false }],
  recommended: '192.0.2.15', fixed: null,
};
const RECEIVER: ReceiverInfo = {
  configured: true, managed_by_config: false, name: 'Living Room', ip: '192.0.2.226', model: 'HomeAccessory17,1',
  bind_ip: '192.0.2.15', client_name: 'HomeStage',
};

const run = (state: WizardState, ...actions: WizardAction[]) => actions.reduce(reduce, state);
const found = () => run(initWizard('first', null), { type: 'scanned', receivers: [DEN, LIVING, KITCHEN] });
const atPin = () => run(found(), { type: 'toPair' }, { type: 'codeShown', sessionId: 's1', at: 0 });
const paired = (network: NetworkInfo = TWO) => run(atPin(), { type: 'pinChanged', pin: '1234' }, { type: 'paired' },
  { type: 'networkLoaded', network });

describe('Find', () => {
  it('starts scanning, then lists receivers with the first HomeView chosen', () => {
    const start = initWizard('first', null);
    expect(start.step).toBe('find');
    expect(start.find).toBe('scanning');
    const s = found();
    expect(s.find).toBe('results');
    expect(s.selected).toBe('A');
    expect(groupReceivers(s.receivers)).toEqual({ homeview: [LIVING, KITCHEN], other: [DEN] });
  });

  it('shows the empty state when nothing answers', () => {
    expect(run(initWizard('first', null), { type: 'scanned', receivers: [] }).find).toBe('empty');
  });

  it('keeps the user’s pick across a rescan when it is still there', () => {
    const s = run(found(), { type: 'select', id: 'B' }, { type: 'scanStarted' }, { type: 'scanned', receivers: [LIVING, KITCHEN] });
    expect(s.selected).toBe('B');
  });

  it('an IP that answers joins the list and is selected; a miss explains itself', () => {
    const ip = run(initWizard('first', null), { type: 'scanned', receivers: [] }, { type: 'enterIp' }, { type: 'ipChanged', text: '192.0.2.99' });
    expect(ip.find).toBe('ip');
    const miss = run(ip, { type: 'ipCheckStarted', token: 1 }, { type: 'ipChecked', token: 1, ip: '192.0.2.99', found: null });
    expect(miss.ipError).toBe('Nothing answered at 192.0.2.99. Check the address, and that the HomeView is turned on.');
    const hit = run(miss, { type: 'ipCheckStarted', token: 2 }, { type: 'ipChecked', token: 2, ip: '192.0.2.226', found: LIVING });
    expect(hit.find).toBe('results');
    expect(hit.selected).toBe('A');
    expect(hit.ipError).toBeNull();
    expect(hit.receivers).toEqual([LIVING]);
  });
});

describe('Pair', () => {
  it('shows the PIN entry once the TV shows a code, and only four digits fit', () => {
    const s = run(atPin(), { type: 'pinChanged', pin: '12a3456' });
    expect(s.step).toBe('pair');
    expect(s.pair).toBe('pin');
    expect(s.pin).toBe('1234');
    expect(s.sessionId).toBe('s1');
  });

  it('a wrong code keeps the digits, then a new code clears them and keeps the session', () => {
    const wrong = run(atPin(), { type: 'pinChanged', pin: '4719' }, { type: 'failed', code: 'pin_mismatch' });
    expect(wrong.pair).toBe('wrong');
    expect(wrong.pin).toBe('4719');
    expect(run(wrong, { type: 'pinChanged', pin: '1' }).pin).toBe('4719'); // the TV needs a new code first
    const again = run(wrong, { type: 'codeShown', sessionId: 's1', at: 5_000 });
    expect(again.pair).toBe('pin');
    expect(again.pin).toBe('');
    expect(again.codeShownAt).toBe(5_000);
  });

  it('an expired session needs a fresh one', () => {
    const s = run(atPin(), { type: 'failed', code: 'expired' });
    expect(s.pair).toBe('expired');
    expect(s.sessionId).toBeNull();
  });

  it('counts the code down from two minutes', () => {
    expect(codeExpiresIn(18_000, 0)).toBe('1:42');
    expect(codeExpiresIn(200_000, 0)).toBe('0:00');
  });

  it('cancelling the pairing drops the session and goes back to the code button', () => {
    const s = run(atPin(), { type: 'pinChanged', pin: '12' }, { type: 'sessionEnded' });
    expect(s.sessionId).toBeNull();
    expect(s.pin).toBe('');
    expect(s.pair).toBe('ready');
  });

  it('leaving Pair for Find drops the session, even after pairing, so another pick starts fresh', () => {
    const back = run(paired(), { type: 'back' });
    expect(back.step).toBe('pair');
    expect(back.sessionId).toBe('s1');
    const find = run(back, { type: 'back' });
    expect(find.step).toBe('find');
    expect(find.sessionId).toBeNull();
    expect(find.pin).toBe('');
  });

  it('the pairing name falls back to the default and is capped', () => {
    expect(pairingName('  ')).toBe(DEFAULT_CLIENT_NAME);
    expect(pairingName(' Stage ')).toBe('Stage');
    const s = run(found(), { type: 'nameChanged', text: 'x'.repeat(60) });
    expect(s.clientName).toHaveLength(CLIENT_NAME_MAX);
  });
});

describe('Network', () => {
  it('preselects the address on the receiver’s network', () => {
    const s = paired();
    expect(s.step).toBe('network');
    expect(s.bindIp).toBe('192.0.2.15');
    expect(run(s, { type: 'pickAddress', ip: '198.51.100.10' }).bindIp).toBe('198.51.100.10');
  });

  it('with no match, preselects the first address', () => {
    const s = paired({ ...TWO, recommended: null, addresses: TWO.addresses.map((a) => ({ ...a, same_network: false })) });
    expect(s.bindIp).toBe('192.0.2.15');
  });

  it('with one address (or one fixed by the config) it skips to Test', () => {
    const one = paired({ addresses: [TWO.addresses[0]!], recommended: '192.0.2.15', fixed: null });
    expect(one.step).toBe('test');
    expect(one.networkSkipped).toBe(true);
    expect(one.bindIp).toBe('192.0.2.15');
    const fixed = paired({ ...TWO, fixed: '198.51.100.10' });
    expect(fixed.step).toBe('test');
    expect(fixed.bindIp).toBe('198.51.100.10');
    expect(stepIndex(fixed)).toBe(3);
  });
});

describe('Test and finish', () => {
  it('plays for the server’s seconds, then offers Play again; I don’t shows tips; I see it finishes', () => {
    const playing = run(paired(), { type: 'testStarted', seconds: 15, at: 1_000 });
    expect(playing.step).toBe('test');
    expect(playing.test).toBe('playing');
    expect(countdownLeft(playing, 5_000)).toBe(11);
    expect(countdownLeft(playing, 99_000)).toBe(0);
    expect(run(playing, { type: 'testEnded' }).test).toBe('ended');
    expect(run(playing, { type: 'dont' }).test).toBe('dont');
    const done = run(playing, { type: 'committed' });
    expect(done.step).toBe('done');
    expect(stepIndex(done)).toBe(4);
  });

  it('Back goes to Network, or to Pair when Network was skipped', () => {
    const playing = run(paired(), { type: 'testStarted', seconds: 15, at: 0 });
    expect(run(playing, { type: 'back' }).step).toBe('network');
    const skipped = run(paired({ addresses: [TWO.addresses[0]!], recommended: null, fixed: null }),
      { type: 'testStarted', seconds: 15, at: 0 });
    expect(run(skipped, { type: 'back' }).step).toBe('pair');
    expect(run(run(paired(), { type: 'back' }), { type: 'back' }).step).toBe('find');
  });

  it('a failed test drops the session and goes back to Pair with an explanation', () => {
    const s = run(paired(), { type: 'failed', code: 'test_failed' });
    expect(s.step).toBe('pair');
    expect(s.pair).toBe('ready');
    expect(s.sessionId).toBeNull();
    expect(s.error?.title).toBe('The test picture didn’t play');
  });

  it('a busy receiver keeps the session and asks to play again', () => {
    const s = run(paired(), { type: 'testStarted', seconds: 15, at: 0 }, { type: 'failed', code: 'receiver_busy' });
    expect(s.step).toBe('test');
    expect(s.sessionId).toBe('s1');
    expect(s.test).toBe('ended');
    expect(s.error?.title).toBe('Something else is playing on the HomeView');
  });
  it('any other failure while testing stops the countdown and offers Play again', () => {
    const s = run(paired(), { type: 'testStarting' }, { type: 'failed', code: 'bad_address' });
    expect(s.step).toBe('test');
    expect(s.test).toBe('ended');
    expect(s.sessionId).toBe('s1');
    expect(s.error?.title).toBe('That address can’t be used');
  });
});

describe('error copy', () => {
  it.each([
    ['unreachable', 'Can’t reach Living Room'],
    ['busy', 'Setup is open somewhere else'],
    ['save_failed', 'The pairing couldn’t be saved'],
    ['managed_by_config', 'Managed by your config file'],
    ['bad_ip', 'Use the HomeView’s address on your home network'],
    ['weird_code', 'That didn’t work'],
  ])('%s reads as "%s"', (code, title) => {
    expect(run(atPin(), { type: 'failed', code }).error?.title).toBe(title);
  });

  it('clears the error on the next step', () => {
    const s = run(atPin(), { type: 'failed', code: 'unreachable' }, { type: 'codeShown', sessionId: 's2', at: 0 });
    expect(s.error).toBeNull();
  });
});

describe('re-pair and managed', () => {
  it('re-pair checks the known address first, then pairs that receiver', () => {
    const s = initWizard('repair', RECEIVER);
    expect(s.step).toBe('pair');
    expect(s.pair).toBe('checking');
    const ok = run(s, { type: 'repairFound', found: LIVING });
    expect(ok.pair).toBe('ready');
    expect(ok.selected).toBe('A');
    expect(ok.clientName).toBe('HomeStage');
  });

  it('re-pair falls back to Find with a notice when the receiver moved', () => {
    const s = run(initWizard('repair', RECEIVER), { type: 'repairMissing' });
    expect(s.step).toBe('find');
    expect(s.find).toBe('scanning');
    expect(s.findNotice).toBe('Living Room wasn’t at 192.0.2.226. Pick it from the list.');
  });

  it('switch starts at Find, and managed receivers are read-only', () => {
    expect(initWizard('switch', RECEIVER).step).toBe('find');
    expect(initWizard('first', { ...RECEIVER, managed_by_config: true }).managed).toBe(true);
  });
});

describe('deviceKind', () => {
  it.each([
    [LIVING, 'HomeView', 'tv'],
    [DEN, 'Apple TV', 'box'],
    [{ ...DEN, model: 'AudioAccessory5,1' }, 'HomePod', 'speaker'],
    [{ ...DEN, model: null }, 'AirPlay device', 'tv'],
  ])('%#: labels and draws each model', (found, label, icon) => {
    expect(deviceKind(found)).toEqual({ label, icon });
  });
});

describe('Find: checking an IP address', () => {
  const ip = () => run(initWizard('first', null), { type: 'scanned', receivers: [] }, { type: 'enterIp' },
    { type: 'ipChanged', text: '192.0.2.99' });
  const checking = () => run(ip(), { type: 'ipCheckStarted', token: 1 });

  it('is busy from the moment the check starts until its answer lands', () => {
    expect(ip().ipCheck).toBeNull();
    expect(checking().ipCheck).toBe(1);
    expect(run(checking(), { type: 'ipChecked', token: 1, ip: '192.0.2.99', found: null }).ipCheck).toBeNull();
  });

  it('a second submit while one is in flight does not start another', () => {
    const s = run(checking(), { type: 'ipCheckStarted', token: 2 });
    expect(s.ipCheck).toBe(1);
  });

  it('a late answer after the field changed is dropped', () => {
    const s = run(checking(), { type: 'ipChanged', text: '192.0.2.5' }, { type: 'ipChecked', token: 1, ip: '192.0.2.99', found: LIVING });
    expect(s.ipCheck).toBeNull();
    expect(s.find).toBe('ip');
    expect(s.receivers).toEqual([]);
    expect(s.ipError).toBeNull();
  });

  it('a late answer after going back is dropped', () => {
    const s = run(checking(), { type: 'back' }, { type: 'ipChecked', token: 1, ip: '192.0.2.99', found: LIVING });
    expect(s.find).toBe('empty');
    expect(s.receivers).toEqual([]);
    expect(s.selected).toBeNull();
  });

  it('an old answer cannot land on a newer check of the same address', () => {
    const s = run(checking(), { type: 'ipChanged', text: '192.0.2.5' }, { type: 'ipChanged', text: '192.0.2.99' },
      { type: 'ipCheckStarted', token: 2 }, { type: 'ipChecked', token: 1, ip: '192.0.2.99', found: null });
    expect(s.ipCheck).toBe(2);
    expect(s.ipError).toBeNull();
  });

  it('a failed check ends the busy state and shows the error', () => {
    const s = run(checking(), { type: 'ipCheckFailed', token: 1, code: 'network' });
    expect(s.ipCheck).toBeNull();
    expect(s.error).not.toBeNull();
  });

  it('an error after the field changed is dropped', () => {
    const s = run(checking(), { type: 'ipChanged', text: '192.0.2.5' }, { type: 'ipCheckFailed', token: 1, code: 'network' });
    expect(s.error).toBeNull();
  });

  it('an error after going back is dropped', () => {
    const s = run(checking(), { type: 'back' }, { type: 'ipCheckFailed', token: 1, code: 'network' });
    expect(s.error).toBeNull();
  });

  it('searching the network again abandons the check, so its late answer cannot cut the scan short', () => {
    const s = run(checking(), { type: 'scanStarted' }, { type: 'ipChecked', token: 1, ip: '192.0.2.99', found: LIVING });
    expect(s.find).toBe('scanning');
    expect(s.ipCheck).toBeNull();
    expect(s.receivers).toEqual([]);
  });
});
