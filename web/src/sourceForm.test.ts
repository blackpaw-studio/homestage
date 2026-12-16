import { describe, expect, it } from 'vitest';
import type { Card, CardSource, NowPlayingSource, StreamSource } from './api';
import { emptyCard } from './cardForm';
import {
  MAX_SOURCES,
  emptySource,
  setKind,
  sourceErrorsFromServer,
  streamKind,
  toDraft,
  toSourcePayload,
  validateSource,
  validateSourceList,
} from './sourceForm';

const STREAM: StreamSource = { id: 'camera', name: 'Camera', kind: 'stream', url: 'rtsp://cam.lan:554/stream', crop: null };
const SOURCE = toDraft(STREAM);
const CARD: CardSource = {
  id: 'delivery', name: 'Delivery', kind: 'card',
  card: { title: 'Dinner', fields: [{ label: 'PIN', entity_id: 'sensor.pin', attribute: null }], highlight_field: 0, image_entity: null, map: null },
};
const NP: NowPlayingSource = { id: 'tv-time', name: 'TV time', kind: 'now_playing', now_playing: { device_id: 'living-room' } };

describe('validateSource', () => {
  it('accepts every scheme the server accepts', () => {
    for (const url of ['http://cam/x', 'https://cam/x', 'rtsp://cam/x', 'rtsps://cam:322/x']) {
      expect(validateSource({ ...SOURCE, url })).toEqual({});
    }
  });

  it.each([
    ['ftp://cam/x', 'scheme'],
    ['rtsp://', 'no host'],
    ['rtsp://cam/a b', 'inner whitespace'],
    ['', 'empty'],
    [`http://cam/${'a'.repeat(2048)}`, 'over 2048 characters'],
  ])('rejects %s (%s)', (url) => {
    expect(validateSource({ ...SOURCE, url })).toHaveProperty('url');
  });

  it('requires a name of 1–60 characters after trimming', () => {
    expect(validateSource({ ...SOURCE, name: '   ' })).toHaveProperty('name');
    expect(validateSource({ ...SOURCE, name: 'a'.repeat(61) })).toHaveProperty('name');
    expect(validateSource({ ...SOURCE, name: ` ${'a'.repeat(60)} ` })).toEqual({});
  });

  it('allows a null crop and checks a crop’s fields like the server (even, non-negative, positive size)', () => {
    expect(validateSource({ ...SOURCE, crop: null })).toEqual({});
    expect(validateSource({ ...SOURCE, crop: { x: 0, y: 2, size: 720 } })).toEqual({});
    expect(validateSource({ ...SOURCE, crop: { x: -2, y: 1, size: 0 } })).toEqual({
      'crop.x': expect.any(String),
      'crop.y': expect.any(String),
      'crop.size': expect.any(String),
    });
    expect(validateSource({ ...SOURCE, crop: { x: 0, y: 0, size: 3 } })).toHaveProperty('crop.size');
  });

  it('starts a new source empty and invalid', () => {
    const draft = emptySource();
    expect(draft.id).toBeNull();
    expect(Object.keys(validateSource(draft)).sort()).toEqual(['name', 'url']);
  });

  it('checks a card’s name and card, never a URL or crop', () => {
    const draft = setKind(emptySource(), 'card');
    expect(Object.keys(validateSource(draft)).sort()).toEqual(['card.title', 'name']);
    expect(validateSource(toDraft(CARD))).toEqual({});
  });
});

describe('kinds', () => {
  it('fills the parts a kind lacks so switching never loses input', () => {
    expect(toDraft(STREAM).card).toEqual(emptyCard());
    expect(toDraft(CARD)).toMatchObject({ url: '', crop: null, card: CARD.card });
  });

  it('keeps the URL and crop in the draft while it is a card, and back', () => {
    const draft = { ...SOURCE, crop: { x: 0, y: 0, size: 720 } };
    const back = setKind(setKind(draft, 'card'), 'stream');
    expect(back).toEqual(draft);
  });
});

describe('validateSourceList', () => {
  it('caps the list at the server’s limit', () => {
    const many = (n: number) => Array.from({ length: n }, (_, i) => ({ ...SOURCE, id: `s${i}` }));
    expect(validateSourceList(many(MAX_SOURCES))).toEqual({});
    expect(validateSourceList(many(MAX_SOURCES + 1))).toHaveProperty('sources');
  });
});

describe('sourceErrorsFromServer', () => {
  it('keeps only this source’s fields, relative to it', () => {
    const fields = { 'sources.1.url': 'bad', 'sources.1.crop': 'too big', 'sources.10.name': 'other', 'rules.1.name': 'x' };
    expect(sourceErrorsFromServer(fields, 1)).toEqual({ url: 'bad', crop: 'too big' });
  });
});

describe('toSourcePayload', () => {
  it('trims the name and URL and returns a new object', () => {
    const draft = { ...SOURCE, name: '  Camera ', url: ' rtsp://cam/x ' };
    const out = toSourcePayload(draft);
    expect(out).toEqual({ ...STREAM, url: 'rtsp://cam/x', clock: true });
    expect(draft.name).toBe('  Camera ');
  });

  it('sends a card without the URL or crop kept in its draft', () => {
    const draft = { ...toDraft(CARD), url: 'rtsp://cam/x', crop: { x: 0, y: 0, size: 720 } };
    expect(toSourcePayload(draft)).toEqual({ ...CARD, clock: true });
  });
});

describe('streamKind', () => {
  it('names the kind and host, never the path, query or credentials', () => {
    expect(streamKind('rtsps://user:pw@192.168.1.40:7441/kX9pQ?token=t')).toEqual({ kind: 'RTSP', host: '192.168.1.40:7441' });
    expect(streamKind('https://cam.example.com/camera/index.m3u8')).toEqual({ kind: 'HLS', host: 'cam.example.com' });
    expect(streamKind('ftp://x/y')).toBeNull();
    expect(streamKind('not a url')).toBeNull();
  });
});

describe('the Now Playing kind', () => {
  it('round-trips a Now Playing source and sends only its device', () => {
    const draft = toDraft(NP);
    expect(draft).toMatchObject({ kind: 'now_playing', deviceId: 'living-room', url: '', crop: null, card: emptyCard() });
    expect(toSourcePayload(draft)).toEqual({ ...NP, clock: true });
  });

  it('needs a name and an Apple TV, never a URL, crop or card', () => {
    const draft = setKind(emptySource(), 'now_playing');
    expect(Object.keys(validateSource(draft)).sort()).toEqual(['name', 'now_playing.device_id']);
    expect(validateSource(toDraft(NP))).toEqual({});
  });

  it('keeps the stream and card parts while it is Now Playing, and the device while it is not', () => {
    const draft = { ...SOURCE, crop: { x: 0, y: 0, size: 720 } };
    const np = { ...setKind(draft, 'now_playing'), deviceId: 'den' };
    expect(setKind(np, 'stream')).toEqual({ ...draft, deviceId: 'den' });
    expect(setKind(setKind(np, 'card'), 'now_playing').deviceId).toBe('den');
  });

  it('fills an empty device for the other kinds', () => {
    expect(toDraft(STREAM).deviceId).toBe('');
    expect(emptySource().deviceId).toBe('');
  });
});

describe('a Now Playing source on an HA media player', () => {
  const HA_NP: NowPlayingSource = { id: 'kitchen', name: 'Kitchen', kind: 'now_playing', now_playing: { entity_id: 'media_player.kitchen_speaker' } };

  it('round-trips and sends only the entity', () => {
    const draft = toDraft(HA_NP);
    expect(draft).toMatchObject({ npBackend: 'ha', entityId: 'media_player.kitchen_speaker', deviceId: '' });
    expect(toSourcePayload(draft)).toEqual({ ...HA_NP, clock: true });
    expect(toDraft(NP).npBackend).toBe('apple_tv');
  });

  it('needs a media player id, and keeps the Apple TV pick when switching back', () => {
    const draft = { ...toDraft(NP), npBackend: 'ha' as const };
    expect(validateSource(draft)).toEqual({ 'now_playing.entity_id': 'Pick a media player.' });
    expect(validateSource({ ...draft, entityId: 'light.kitchen' })).toHaveProperty('now_playing.entity_id');
    expect(validateSource({ ...draft, entityId: 'media_player.den' })).toEqual({});
    expect(toSourcePayload({ ...draft, npBackend: 'apple_tv' })).toEqual({ ...NP, clock: true });
  });
});

describe('a stream from a camera entity, with an overlay card', () => {
  const PANEL: Card = {
    title: 'Print', fields: [{ label: 'Done', entity_id: 'sensor.print_end', attribute: null }], highlight_field: null,
    image_entity: null, map: null, layout: 'progress', progress: { end: 0, start: null, percent: null, details: [] },
  };
  const CAMERA: StreamSource = { id: 'printer', name: 'Printer', kind: 'stream', camera_entity: 'camera.printer', crop: null, overlay: { card: PANEL } };

  it('round-trips a camera stream with its overlay and sends no URL', () => {
    const draft = toDraft(CAMERA);
    expect(draft.video).toBe('camera');
    expect(draft.overlayOn).toBe(true);
    expect(toSourcePayload(draft)).toEqual({ ...CAMERA, clock: true });
    expect(toSourcePayload(draft)).not.toHaveProperty('url');
  });

  it('sends a URL stream without an overlay, with only the clock added to its old shape', () => {
    expect(toSourcePayload(SOURCE)).toEqual({ ...STREAM, clock: true });
    expect(Object.keys(toSourcePayload(SOURCE)).sort()).toEqual(['clock', 'crop', 'id', 'kind', 'name', 'url']);
  });

  it('sends only the chosen video: the camera, not a URL kept in the draft', () => {
    const draft = { ...toDraft(CAMERA), url: 'rtsp://cam/x' };
    expect(toSourcePayload(draft)).not.toHaveProperty('url');
    expect(toSourcePayload({ ...draft, video: 'url' })).toMatchObject({ url: 'rtsp://cam/x' });
    expect(toSourcePayload({ ...draft, video: 'url' })).not.toHaveProperty('camera_entity');
  });

  it('needs a camera.* entity and no URL when the video is a camera', () => {
    const draft = { ...toDraft(CAMERA), url: '' };
    expect(validateSource(draft)).toEqual({});
    for (const camera of ['', 'image.printer', 'camera.Printer', 'camera.a b']) {
      expect(validateSource({ ...draft, cameraEntity: camera })).toHaveProperty('camera_entity');
    }
    expect(validateSource({ ...draft, video: 'url' })).toHaveProperty('url');
  });

  it('checks the overlay card like a progress card, under overlay.card', () => {
    const draft = toDraft(CAMERA);
    expect(validateSource({ ...draft, overlay: { ...PANEL, title: ' ' } })).toHaveProperty(['overlay.card.title']);
    expect(validateSource({ ...draft, overlay: { ...PANEL, progress: { ...PANEL.progress!, end: null } } }))
      .toHaveProperty(['overlay.card.progress.end']);
  });

  it('keeps a switched-off overlay in the draft but neither checks nor sends it', () => {
    const off = { ...toDraft(CAMERA), overlayOn: false, overlay: { ...PANEL, title: '' } };
    expect(validateSource(off)).toEqual({});
    expect(toSourcePayload(off)).not.toHaveProperty('overlay');
    expect(toDraft(STREAM).overlayOn).toBe(false);
    expect(toDraft(STREAM).overlay.layout).toBe('progress');  // a new overlay starts as a progress card
  });

  it('sends the overlay as a progress card without a picture', () => {
    const draft = { ...toDraft(CAMERA), overlay: { ...PANEL, image_entity: 'camera.other', image_crop: { x: 0, y: 0, size: 2 } } };
    const sent = toSourcePayload(draft);
    expect(sent.kind === 'stream' && sent.overlay?.card).toMatchObject({ layout: 'progress', image_entity: null });
    expect(sent.kind === 'stream' && sent.overlay?.card).not.toHaveProperty('image_crop');
  });
});

describe('the header clock setting', () => {
  const KINDS: readonly [string, StreamSource | CardSource | NowPlayingSource][] = [['stream', STREAM], ['card', CARD], ['now_playing', NP]];

  it.each(KINDS)('reads an absent clock as on for a %s source and a new draft', (_kind, source) => {
    expect(toDraft(source).clock).toBe(true);
    expect(emptySource().clock).toBe(true);
  });

  it.each(KINDS)('sends the clock with a %s source, defaulting to true', (_kind, source) => {
    expect(toSourcePayload(toDraft(source))).toHaveProperty('clock', true);
  });

  it.each(KINDS)('keeps an off clock through a %s source’s draft and payload', (_kind, source) => {
    const draft = toDraft({ ...source, clock: false });
    expect(draft.clock).toBe(false);
    expect(toSourcePayload(draft)).toHaveProperty('clock', false);
  });

  it('keeps the choice when the kind changes, and never makes it invalid', () => {
    const off = { ...SOURCE, clock: false };
    expect(setKind(off, 'card').clock).toBe(false);
    expect(validateSource(off)).toEqual({});
  });
});

describe('the header position setting', () => {
  it('reads an absent position as top for a stream source and a new draft', () => {
    expect(toDraft(STREAM).headerPosition).toBe('top');
    expect(emptySource().headerPosition).toBe('top');
  });

  it('leaves the field out of a top stream payload, so its shape is unchanged', () => {
    expect(toSourcePayload(toDraft(STREAM))).not.toHaveProperty('header_position');
  });

  it('keeps a bottom header through a stream source’s draft and payload', () => {
    const draft = toDraft({ ...STREAM, header_position: 'bottom' });
    expect(draft.headerPosition).toBe('bottom');
    expect(toSourcePayload(draft)).toHaveProperty('header_position', 'bottom');
  });

  it('sends nothing for a card or Now Playing source, even after switching kind from a bottom stream', () => {
    const bottom = toDraft({ ...STREAM, header_position: 'bottom' });
    expect(toSourcePayload({ ...bottom, kind: 'card', card: CARD.card })).not.toHaveProperty('header_position');
    expect(toSourcePayload({ ...bottom, kind: 'now_playing', deviceId: 'den' })).not.toHaveProperty('header_position');
  });

  it('never sends bottom while an overlay is on, as the server rejects the pair', () => {
    const draft = { ...toDraft({ ...STREAM, header_position: 'bottom' }), overlayOn: true };
    expect(toSourcePayload(draft)).not.toHaveProperty('header_position');
  });
});
