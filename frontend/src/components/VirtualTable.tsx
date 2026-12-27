import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

type VirtualTableProps<T> = {
  rows: T[];
  rowKey: (row: T, index: number) => string | number;
  columns: ReactNode;
  renderRow: (row: T, index: number) => ReactNode;
  colSpan: number;
  rowHeight?: number;
  maxHeight?: number;
  overscan?: number;
  threshold?: number;
  className?: string;
  ariaLabel?: string;
  footer?: ReactNode;
};

/**
 * Lightweight table windowing: only the visible rows (plus a small overscan) are
 * rendered in the DOM. Long tables therefore stay fast with thousands of rows.
 * Short tables keep the normal table markup without any spacer rows.
 */
export function VirtualTable<T>({
  rows, rowKey, columns, renderRow, colSpan, rowHeight = 48, maxHeight = 540,
  overscan = 6, threshold = 60, className = '', ariaLabel, footer,
}: VirtualTableProps<T>) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const virtual = rows.length > threshold;

  useEffect(() => {
    if (containerRef.current) containerRef.current.scrollTop = 0;
    setScrollTop(0);
  }, [rows.length, virtual]);

  const { start, end } = useMemo(() => {
    if (!virtual) return { start: 0, end: rows.length };
    const visibleCount = Math.ceil(maxHeight / rowHeight) + overscan * 2;
    const first = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan);
    return { start: first, end: Math.min(rows.length, first + visibleCount) };
  }, [virtual, rows.length, scrollTop, rowHeight, maxHeight, overscan]);

  const visibleRows = rows.slice(start, end);
  const topHeight = virtual ? start * rowHeight : 0;
  const bottomHeight = virtual ? (rows.length - end) * rowHeight : 0;

  return (
    <div
      ref={containerRef}
      className="table-wrap virtual-table-wrap"
      style={virtual ? { maxHeight, overflowY: 'auto' } : undefined}
      onScroll={virtual ? event => setScrollTop(event.currentTarget.scrollTop) : undefined}
      role="region"
      aria-label={ariaLabel}
      tabIndex={virtual ? 0 : undefined}
      data-virtualized={virtual ? 'true' : 'false'}
    >
      <table className={className}>
        <thead><tr>{columns}</tr></thead>
        <tbody>
          {topHeight > 0 && (
            <tr aria-hidden="true" className="virtual-spacer">
              <td colSpan={colSpan} style={{ height: topHeight, padding: 0, border: 0 }} />
            </tr>
          )}
          {visibleRows.map((row, offset) => {
            const index = start + offset;
            return <Fragment key={rowKey(row, index)}>{renderRow(row, index)}</Fragment>;
          })}
          {bottomHeight > 0 && (
            <tr aria-hidden="true" className="virtual-spacer">
              <td colSpan={colSpan} style={{ height: bottomHeight, padding: 0, border: 0 }} />
            </tr>
          )}
        </tbody>
        {footer && <tfoot>{footer}</tfoot>}
      </table>
    </div>
  );
}
