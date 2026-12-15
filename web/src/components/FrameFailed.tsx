// "Couldn't grab a frame": shared by the source editor's frame and the dashboard hero, so a failed
// snapshot reads the same everywhere.
import type { FrameState } from '../frames';
import { Button, Icon } from './ui';

export interface FrameFailedProps {
  readonly frame: Extract<FrameState, { phase: 'failed' }>;
  /** What to try next. */
  readonly failedHint: string;
  /** More to say after the hint (the editor mentions the crop it can still take). */
  readonly detail?: string;
  /** Where to fix the source; shown as a link when set. */
  readonly sourceHref?: string;
  readonly onRetry?: () => void;
}

export function FrameFailed({ frame, failedHint, detail, sourceHref, onRetry }: FrameFailedProps) {
  return (
    <div class="frame-state" role="alert">
      {Icon.photo()}
      <h2>Couldn’t grab a frame</h2>
      <p>
        {frame.timedOut ? 'The source didn’t answer within 15 seconds.' : frame.message} {failedHint}
        {detail ? ` ${detail}` : ''}
      </p>
      {sourceHref ? <a class="btn btn--small" href={sourceHref}>Open the source</a> : null}
      {onRetry ? <Button small primary icon="refresh" label="Try again" onClick={onRetry} /> : null}
    </div>
  );
}
