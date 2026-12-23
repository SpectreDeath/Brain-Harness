export function Dialog({ title, onClose }: { title: string; onClose: () => void }) {
  return (
    <div role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} data-motion="prefers-reduced-motion">
      <button type="button" aria-label="Close dialog" onClick={onClose}>Close</button>
    </div>
  );
}
