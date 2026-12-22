import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import {
  faBackwardFast,
  faCaretDown,
  faCaretUp,
  faChevronLeft,
  faChevronRight,
  faForwardFast,
  faSpinner,
} from '@fortawesome/free-solid-svg-icons';
import { type ReactNode, useState } from 'react';
import { IconButton, Modal } from './ui';

export interface Column<T> {
  key: string;
  title: string;
  /** Hide the heading visually, for icon columns. */
  bare?: boolean;
  sortKey?: string;
  /** Always shown, and left out of the table options. */
  fixed?: boolean;
  hiddenByDefault?: boolean;
  className?: string;
  render: (row: T) => ReactNode;
}

export interface Sort {
  key: string;
  direction: 'ascending' | 'descending';
}

export function Table<T extends { id: number }>(props: {
  columns: Column<T>[];
  rows: T[];
  caption: string;
  sort?: Sort;
  onSort?: (sort: Sort) => void;
  selected?: ReadonlySet<number>;
  onSelect?: (selected: Set<number>) => void;
  rowLabel?: (row: T) => string;
}) {
  const { rows, sort, selected, onSelect } = props;
  const [anchor, setAnchor] = useState<number | null>(null);
  const allSelected = rows.length > 0 && rows.every((row) => selected?.has(row.id));

  const toggle = (index: number, checked: boolean, range: boolean) => {
    const next = new Set(selected);
    const from = range && anchor !== null ? Math.min(anchor, index) : index;
    const to = range && anchor !== null ? Math.max(anchor, index) : index;
    for (const row of rows.slice(from, to + 1)) {
      if (checked) {
        next.add(row.id);
      } else {
        next.delete(row.id);
      }
    }
    setAnchor(index);
    onSelect?.(next);
  };

  return (
    <div className="table-scroll" tabIndex={-1}>
      <table>
        <caption className="visually-hidden">{props.caption}</caption>
        <thead>
          <tr>
            {onSelect && (
              <th className="cell-check">
                <input
                  type="checkbox"
                  aria-label="Select all on this page"
                  checked={allSelected}
                  onChange={() => onSelect(new Set(allSelected ? [] : rows.map((row) => row.id)))}
                />
              </th>
            )}
            {props.columns.map((column) => {
              const active = column.sortKey !== undefined && sort?.key === column.sortKey;
              return (
                <th
                  key={column.key}
                  className={column.className}
                  aria-sort={active ? sort.direction : undefined}
                >
                  {column.sortKey && props.onSort ? (
                    <button
                      type="button"
                      className="sort"
                      onClick={() =>
                        props.onSort!({
                          key: column.sortKey!,
                          direction:
                            active && sort.direction === 'ascending' ? 'descending' : 'ascending',
                        })
                      }
                    >
                      {column.title}
                      {active && (
                        <FontAwesomeIcon
                          icon={sort.direction === 'ascending' ? faCaretUp : faCaretDown}
                        />
                      )}
                    </button>
                  ) : (
                    <span className={column.bare ? 'visually-hidden' : ''}>{column.title}</span>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={row.id} className={selected?.has(row.id) ? 'selected' : ''}>
              {onSelect && (
                <td className="cell-check">
                  <input
                    type="checkbox"
                    aria-label={`Select ${props.rowLabel?.(row) ?? row.id}`}
                    checked={selected?.has(row.id) ?? false}
                    onChange={(event) =>
                      toggle(
                        index,
                        event.target.checked,
                        (event.nativeEvent as MouseEvent).shiftKey === true
                      )
                    }
                  />
                </td>
              )}
              {props.columns.map((column) => (
                <td key={column.key} className={column.className}>
                  {column.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Pager(props: {
  page: number;
  pageSize: number;
  total: number;
  fetching: boolean;
  onPage: (page: number) => void;
}) {
  const { page } = props;
  const pages = Math.max(1, Math.ceil(props.total / props.pageSize));
  return (
    <div className="pager">
      <div className="pager-side">
        {props.fetching && <FontAwesomeIcon icon={faSpinner} spin />}
      </div>
      <nav aria-label="Pages">
        <IconButton icon={faBackwardFast} label="First page" disabled={page <= 1} onClick={() => props.onPage(1)} />
        <IconButton icon={faChevronLeft} label="Previous page" disabled={page <= 1} onClick={() => props.onPage(page - 1)} />
        <span className="pager-number">
          {page} / {pages}
        </span>
        <IconButton icon={faChevronRight} label="Next page" disabled={page >= pages} onClick={() => props.onPage(page + 1)} />
        <IconButton icon={faForwardFast} label="Last page" disabled={page >= pages} onClick={() => props.onPage(pages)} />
      </nav>
      <div className="pager-side right">Total records: {props.total}</div>
    </div>
  );
}

export function TableOptions<T>(props: {
  columns: Column<T>[];
  hidden: string[];
  pageSize: number;
  onHidden: (hidden: string[]) => void;
  onPageSize: (size: number) => void;
  onClose: () => void;
}) {
  return (
    <Modal title="Table Options" onClose={props.onClose}>
      <label className="field">
        <span>Page Size</span>
        <select
          value={props.pageSize}
          onChange={(event) => props.onPageSize(Number(event.target.value))}
        >
          {[10, 20, 50, 100, 250].map((size) => (
            <option key={size}>{size}</option>
          ))}
        </select>
      </label>
      <fieldset className="field">
        <legend>Columns</legend>
        <div>
          {props.columns
            .filter((column) => !column.fixed)
            .map((column) => (
              <label key={column.key} className="check">
                <input
                  type="checkbox"
                  checked={!props.hidden.includes(column.key)}
                  onChange={(event) =>
                    props.onHidden(
                      event.target.checked
                        ? props.hidden.filter((key) => key !== column.key)
                        : [...props.hidden, column.key]
                    )
                  }
                />
                {column.title}
              </label>
            ))}
        </div>
      </fieldset>
    </Modal>
  );
}
