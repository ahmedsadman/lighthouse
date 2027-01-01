interface Props {
  value: number | null;
  onChange: (v: number | null) => void;
}

export const MAX_YOE = 40;

/** Minimum years of experience: "Any", then "0+ yrs" … "40+ yrs". The same control in Jobs and Settings; stepping
 * down from 0 goes back to Any. Wrap it in a group that carries the label. */
export function YoeStepper({ value, onChange }: Props) {
  return (
    <div class="yoe-step">
      <button
        type="button"
        aria-label="Decrease minimum experience"
        disabled={value === null}
        onClick={() => onChange(value !== null && value > 0 ? value - 1 : null)}
      >
        <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M5 12h14" />
        </svg>
      </button>
      <span class="yoe-val num" data-testid="min-yoe" aria-live="polite">
        {value === null ? "Any" : `${value}+ yrs`}
      </span>
      <button
        type="button"
        aria-label="Increase minimum experience"
        disabled={value !== null && value >= MAX_YOE}
        onClick={() => onChange((value ?? 0) + 1)}
      >
        <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M5 12h14M12 5v14" />
        </svg>
      </button>
    </div>
  );
}
