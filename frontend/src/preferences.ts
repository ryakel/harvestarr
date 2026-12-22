import { useState } from 'react';

/** useState that survives reloads. Falls back when storage is unavailable or stale. */
export function useStored<T>(key: string, initial: T): [T, (value: T) => void] {
  const name = `harvestarr.${key}`;
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(name);
      return raw === null ? initial : (JSON.parse(raw) as T);
    } catch {
      return initial;
    }
  });
  const store = (next: T) => {
    setValue(next);
    try {
      localStorage.setItem(name, JSON.stringify(next));
    } catch {
      // Private browsing; the choice lasts for this visit only.
    }
  };
  return [value, store];
}

export type Theme = 'auto' | 'light' | 'dark';

export function applyTheme(theme: Theme) {
  if (theme === 'auto') {
    delete document.documentElement.dataset.theme;
  } else {
    document.documentElement.dataset.theme = theme;
  }
}

export function storedTheme(): Theme {
  try {
    const theme = JSON.parse(localStorage.getItem('harvestarr.theme') ?? '"auto"');
    return theme === 'light' || theme === 'dark' ? theme : 'auto';
  } catch {
    return 'auto';
  }
}
