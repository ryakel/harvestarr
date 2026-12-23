import type { IconDefinition } from '@fortawesome/fontawesome-svg-core';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faBookmark as faBookmarkOutline } from '@fortawesome/free-regular-svg-icons';
import {
  faBookmark,
  faCaretDown,
  faCheck,
  faSpinner,
  faXmark,
} from '@fortawesome/free-solid-svg-icons';
import { type ReactNode, useEffect, useId, useRef, useState } from 'react';
import type { Tone } from '../format';

export function Label({ tone = 'default', children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`label label-${tone}`}>{children}</span>;
}

export function Alert({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <div className={`alert alert-${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>
      {children}
    </div>
  );
}

export function Loading() {
  return (
    <div className="loading" role="status" aria-label="Loading">
      <FontAwesomeIcon icon={faSpinner} spin size="2x" />
    </div>
  );
}

export function IconButton(props: {
  icon: IconDefinition;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  spin?: boolean;
}) {
  return (
    <button
      type="button"
      className="icon-button"
      title={props.label}
      aria-label={props.label}
      onClick={props.onClick}
      disabled={props.disabled}
    >
      <FontAwesomeIcon icon={props.icon} spin={props.spin} fixedWidth />
    </button>
  );
}

export function Monitored({ value }: { value: boolean }) {
  const text = value ? 'Monitored' : 'Not monitored';
  return (
    <span title={text} role="img" aria-label={text}>
      <FontAwesomeIcon icon={value ? faBookmark : faBookmarkOutline} />
    </span>
  );
}

export function Toolbar({ left, right }: { left?: ReactNode; right?: ReactNode }) {
  return (
    <div className="toolbar">
      <div className="toolbar-section">{left}</div>
      <div className="toolbar-section">{right}</div>
    </div>
  );
}

export function ToolbarButton(props: {
  icon: IconDefinition;
  label: string;
  /** The rest of the label, left out on a phone. */
  detail?: string;
  onClick: () => void;
  disabled?: boolean;
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      className="toolbar-button"
      onClick={props.onClick}
      disabled={props.disabled || props.busy}
    >
      <FontAwesomeIcon icon={props.busy ? faSpinner : props.icon} spin={props.busy} />
      <span>
        {props.label}
        {props.detail && <span className="wide-only"> {props.detail}</span>}
      </span>
    </button>
  );
}

export interface Choice {
  value: string;
  label: string;
}

export function ToolbarMenu(props: {
  icon: IconDefinition;
  label: string;
  choices: Choice[];
  value: string;
  /** Marks the icon when the choice is not the default one. */
  changed?: boolean;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) {
      return;
    }
    root.current?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus();
    const close = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [open]);

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (!open) {
      return;
    }
    if (event.key === 'Escape') {
      setOpen(false);
      button.current?.focus();
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const items = [...root.current!.querySelectorAll<HTMLElement>('[role="menuitemradio"]')];
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const index = items.indexOf(document.activeElement as HTMLElement);
      items[(index + step + items.length) % items.length]?.focus();
    }
  };

  return (
    <div className="menu" ref={root} onKeyDown={onKeyDown}>
      <button
        ref={button}
        type="button"
        className="toolbar-button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="menu-icon">
          <FontAwesomeIcon icon={props.icon} />
          {props.changed && <span className="menu-dot" />}
        </span>
        <span>
          {props.label} <FontAwesomeIcon icon={faCaretDown} size="xs" />
        </span>
      </button>
      {open && (
        <div className="menu-content" role="menu">
          {props.choices.map((choice) => (
            <button
              key={choice.value}
              type="button"
              role="menuitemradio"
              aria-checked={choice.value === props.value}
              onClick={() => {
                props.onChange(choice.value);
                setOpen(false);
                button.current?.focus();
              }}
            >
              {choice.label}
              {choice.value === props.value && <FontAwesomeIcon icon={faCheck} />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function Modal(props: {
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      className={`modal ${props.wide ? 'modal-wide' : ''}`}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        props.onClose();
      }}
      onPointerDown={(event) => event.target === dialog.current && props.onClose()}
    >
      <div className="modal-inner">
        <header>
          <h2 id={titleId}>{props.title}</h2>
          <IconButton icon={faXmark} label="Close" onClick={props.onClose} />
        </header>
        <div className="modal-body">{props.children}</div>
        <footer>
          {props.footer ?? (
            <button type="button" className="button" onClick={props.onClose}>
              Close
            </button>
          )}
        </footer>
      </div>
    </dialog>
  );
}

export function PageContent({
  title,
  toolbar,
  children,
}: {
  title: string;
  toolbar?: ReactNode;
  children: ReactNode;
}) {
  useEffect(() => {
    document.title = `${title} - Harvestarr`;
  }, [title]);
  return (
    <>
      {toolbar}
      <main className="page-body">
        <h1 className="visually-hidden">{title}</h1>
        {children}
      </main>
    </>
  );
}
