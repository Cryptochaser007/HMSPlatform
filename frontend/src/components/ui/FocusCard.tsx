import { useCallback, useEffect, useState, type ButtonHTMLAttributes } from 'react';

export function cardFocusState(active: string | null, id: string) {
  return {
    'data-focused': active === id ? 'true' : undefined,
    'data-dimmed': active !== null && active !== id ? 'true' : undefined,
  } as const;
}

export function useSelectionEscape(active: boolean, clear: () => void) {
  useEffect(() => {
    if (!active) return;
    const onEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if ((event.target instanceof Element && event.target.closest('[role="dialog"], dialog')) ||
          document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]')) return;
      clear();
    };
    window.addEventListener('keydown', onEscape);
    return () => window.removeEventListener('keydown', onEscape);
  }, [active, clear]);
}

export function useFocusGroup(initial: string | null = null) {
  const [selected, setSelected] = useState<string | null>(initial);
  const clear = useCallback(() => setSelected(null), []);
  const toggle = useCallback((id: string) => setSelected(current => current === id ? null : id), []);
  useSelectionEscape(selected !== null, clear);
  return { selected, select: setSelected, toggle, clear };
}

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "onSelect" | "onClick" | "type" | "aria-pressed"> & {
  itemId: string;
  selectedId: string | null;
  onSelect: (id: string) => void;
  visual?: "card" | "trigger";
};

/** Native button for selecting a card. Keep other actions alongside the button. */
export function FocusCard({ itemId, selectedId, onSelect, visual = 'card', className = '', children, ...props }: Props) {
  return <button {...props} {...cardFocusState(selectedId, itemId)} type="button"
    aria-pressed={selectedId === itemId} onClick={() => onSelect(itemId)}
    className={(visual === 'card' ? 'focus-card ' : 'focus-trigger ') + className}>
    {children}
  </button>;
}
