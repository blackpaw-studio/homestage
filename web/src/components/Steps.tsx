// The focused flows' step bar (the receiver wizard, Add Apple TV). Named steps come in as a prop;
// `at` is the current index, or names.length once every step is done.
export interface StepsProps {
  readonly names: readonly string[];
  readonly at: number;
  /** The bar's label once every step is done. */
  readonly doneLabel: string;
}

export function Steps({ names, at, doneLabel }: StepsProps) {
  const label = at < names.length ? `Step ${at + 1} of ${names.length}: ${names[at]}` : doneLabel;
  return (
    <ol class={`steps${names.length === 4 ? '' : ` steps--${names.length}`}`} aria-label={label}>
      {names.map((n, i) => (
        <li key={n} class={i < at ? 'is-done' : undefined} aria-current={i === at ? 'step' : undefined}>{n}</li>
      ))}
    </ol>
  );
}
