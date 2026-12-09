// A progress card's picture crop: the stream's crop editor over a snapshot of the card's image or camera entity.
// Without a crop the card shows the centre of the picture; "Reset crop" goes back to that.
import { useEffect } from 'preact/hooks';
import type { Api, Card } from '../api';
import { fullHeight, type Square } from '../crop/math';
import { usePictures } from '../frames';
import { GroupFoot } from '../pages/common';
import { CropEditor } from './CropEditor';

const FALLBACK_CROP: Square = { x: 0, y: 0, size: 1080 };

export interface ImageCropGroupProps {
  readonly api: Api;
  /** A progress card with `image_entity` set. */
  readonly card: Card;
  readonly entityId: string;
  readonly errors: Readonly<Record<string, string>>;
  readonly tz: string;
  readonly now: Date;
  readonly onChange: (crop: Square | null) => void;
}

export function ImageCropGroup({ api, card, entityId, errors, tz, now, onChange }: ImageCropGroupProps) {
  const pictures = usePictures(api);
  useEffect(() => pictures.ensure(entityId), [pictures.ensure, entityId]);
  const frame = pictures.get(entityId);
  const size = frame.phase === 'ready' ? frame.size : frame.phase === 'loading' || frame.phase === 'failed' ? frame.lastSize : null;
  const crop = card.image_crop ?? (size ? fullHeight(size) : FALLBACK_CROP);
  const error = Object.entries(errors).filter(([k]) => k === 'card.image_crop' || k.startsWith('card.image_crop.')).map(([, v]) => v).join(' ') || null;
  return (
    <section class="group" aria-labelledby="g-image-crop">
      <h2 class="group__label" id="g-image-crop">Picture crop</h2>
      <CropEditor frame={frame} size={size} crop={crop} output={null} tz={tz} now={now} canReset={card.image_crop != null}
        invalid={error !== null} empty={null} failedHint="Check that Home Assistant is connected and the entity is right, then try again."
        onChange={onChange} onReset={() => onChange(null)} onGrab={() => void pictures.grab(entityId)} />
      <GroupFoot error={error}>Choose which square of the picture the card shows. Left alone, it shows the centre.</GroupFoot>
    </section>
  );
}
