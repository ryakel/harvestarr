import {
  faArrowsRotate,
  faCalendarDay,
  faChevronLeft,
  faChevronRight,
  faFilter,
} from '@fortawesome/free-solid-svg-icons';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { type Finding, useApplications, useCalendar, useScan, useTasks } from './api';
import {
  Alert,
  type Choice,
  IconButton,
  Label,
  Loading,
  PageContent,
  Toolbar,
  ToolbarButton,
  ToolbarMenu,
} from './Components/ui';
import { episodeNumber, releaseDay, statusOf } from './format';
import { FindingDetails } from './Wanted/FindingDetails';

const FILTERS: Choice[] = [
  { value: 'monitored', label: 'Monitored' },
  { value: 'unmonitored', label: 'Unmonitored' },
  { value: 'excluded', label: 'Excluded or Snoozed' },
  { value: 'all', label: 'All' },
];
const SHOWN = 4; // a day, before "more"

const monthKey = (day: Date) =>
  `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}`;
const addDays = (day: Date, count: number) =>
  new Date(day.getFullYear(), day.getMonth(), day.getDate() + count);

/** The first of the month in the address, or of this month. */
function parseMonth(text: string | null) {
  const [, year, month] = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(text ?? '') ?? [];
  const now = new Date();
  // Years before 1000 would be read as 19xx, or be refused by the server.
  return Number(year) >= 1000
    ? new Date(Number(year), Number(month) - 1)
    : new Date(now.getFullYear(), now.getMonth());
}

/** 0 for Sunday, as in Date. Not every browser knows. */
function firstWeekday() {
  const locale = new Intl.Locale(navigator.language) as Intl.Locale & {
    getWeekInfo?: () => { firstDay: number };
    weekInfo?: { firstDay: number };
  };
  return ((locale.getWeekInfo?.() ?? locale.weekInfo)?.firstDay ?? 7) % 7;
}

/** Whole weeks around a month. */
function daysAround(month: Date) {
  const before = (month.getDay() - firstWeekday() + 7) % 7;
  const length = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const weeks = Math.ceil((before + length) / 7);
  return Array.from({ length: weeks * 7 }, (_, index) => addDays(month, index - before));
}

export function Calendar() {
  const [params, setParams] = useSearchParams();
  const month = parseMonth(params.get('month'));
  const [filter, setFilter] = useState('monitored');
  const [open, setOpen] = useState<Finding | null>(null);
  const days = daysAround(month);
  // A day more on both sides, because a movie's date is a day in UTC.
  const { data, error } = useCalendar(
    addDays(days[0]!, -1),
    addDays(days[days.length - 1]!, 2),
    filter
  );
  const { data: tasks } = useTasks();
  const scan = useScan();

  const byDay = new Map<number, Finding[]>();
  for (const finding of data ?? []) {
    const day = releaseDay(finding)!.getTime();
    byDay.set(day, [...(byDay.get(day) ?? []), finding]);
  }
  const inMonth = days
    .filter((day) => day.getMonth() === month.getMonth())
    .reduce((count, day) => count + (byDay.get(day.getTime())?.length ?? 0), 0);
  const today = new Date();
  const move = (months: number) =>
    setParams({ month: monthKey(new Date(month.getFullYear(), month.getMonth() + months)) });

  return (
    <PageContent
      title="Calendar"
      toolbar={
        <Toolbar
          left={
            <>
              <ToolbarButton
                icon={faArrowsRotate}
                label="Scan Now"
                busy={scan.isPending || tasks?.some((task) => task.running)}
                onClick={() => scan.mutate({})}
              />
              <span className="toolbar-separator" />
              <ToolbarButton
                icon={faCalendarDay}
                label="Today"
                disabled={monthKey(month) === monthKey(today)}
                onClick={() => setParams({})}
              />
            </>
          }
          right={
            <ToolbarMenu
              icon={faFilter}
              label="Filter"
              choices={FILTERS}
              value={filter}
              changed={filter !== 'monitored'}
              onChange={setFilter}
            />
          }
        />
      }
    >
      <Coverage />
      {scan.error && <Alert tone="danger">{scan.error.message}</Alert>}
      {error && <Alert tone="danger">Error loading the calendar: {error.message}</Alert>}
      <div className="calendar-title">
        <IconButton icon={faChevronLeft} label="Previous month" onClick={() => move(-1)} />
        <h2 aria-live="polite">
          {month.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })}
        </h2>
        <IconButton icon={faChevronRight} label="Next month" onClick={() => move(1)} />
        {data && (
          <span className="muted">
            {inMonth} {inMonth === 1 ? 'item' : 'items'}
          </span>
        )}
      </div>
      {!data && !error && <Loading />}
      {data && (
        <>
          <ul className="weekdays" aria-hidden="true">
            {days.slice(0, 7).map((day) => (
              <li key={day.getDay()}>{day.toLocaleDateString(undefined, { weekday: 'short' })}</li>
            ))}
          </ul>
          <ol className="calendar" aria-label="Days">
            {days.map((day) => (
              <Day
                key={day.getTime()}
                day={day}
                releases={byDay.get(day.getTime()) ?? []}
                outside={day.getMonth() !== month.getMonth()}
                today={day.toDateString() === today.toDateString()}
                onOpen={setOpen}
              />
            ))}
          </ol>
          <p className="muted">
            Shows what has not arrived. Items without a known date are only in the lists under{' '}
            <Link to="/wanted/movies">Wanted</Link>.
          </p>
        </>
      )}
      {open && <FindingDetails finding={open} onClose={() => setOpen(null)} />}
    </PageContent>
  );
}

function Day(props: {
  day: Date;
  releases: Finding[];
  outside: boolean;
  today: boolean;
  onOpen: (finding: Finding) => void;
}) {
  const { day, releases } = props;
  const [all, setAll] = useState(false);
  // Never hide only one: "1 more" takes as much room as the item.
  const shown = all || releases.length <= SHOWN + 1 ? releases : releases.slice(0, SHOWN);
  const classes = [
    'day',
    props.outside && 'outside',
    props.today && 'today',
    releases.length === 0 && 'empty',
  ];
  return (
    <li className={classes.filter(Boolean).join(' ')} aria-current={props.today ? 'date' : undefined}>
      <time dateTime={`${monthKey(day)}-${String(day.getDate()).padStart(2, '0')}`}>
        <span className="wide-only" aria-hidden="true">
          {day.getDate()}
        </span>
        <span className="narrow-only">
          {day.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })}
        </span>
      </time>
      <ul>
        {shown.map((finding) => (
          <li key={finding.id}>
            <Release finding={finding} onOpen={props.onOpen} />
          </li>
        ))}
      </ul>
      {shown.length < releases.length && (
        <button type="button" className="link" onClick={() => setAll(true)}>
          {releases.length - shown.length} more
        </button>
      )}
    </li>
  );
}

function Release({ finding, onOpen }: { finding: Finding; onOpen: (finding: Finding) => void }) {
  const { text, tone } = statusOf(finding);
  const episode = finding.kind === 'episode';
  const time = new Date(finding.releaseDate!).toLocaleTimeString(undefined, {
    hour: 'numeric',
    minute: '2-digit',
  });
  return (
    <button
      type="button"
      className={`release release-${tone} ${finding.monitored ? '' : 'unmonitored'}`}
      title={`${episode ? `${finding.groupTitle} - ${episodeNumber(finding)} - ` : ''}${finding.title}`}
      onClick={() => onOpen(finding)}
    >
      <span>{episode ? finding.groupTitle : finding.title}</span>
      <span className="muted">{episode ? `${episodeNumber(finding)}, ${time}` : 'Movie'}</span>
      <Label tone={tone}>{text}</Label>
    </button>
  );
}

/** An empty calendar must not look like "nothing is missing" when nothing was read. */
function Coverage() {
  const { data: applications } = useApplications();
  const enabled = applications?.filter((app) => app.enabled);
  if (enabled?.length === 0) {
    return (
      <Alert tone="info">
        No application is connected. <Link to="/settings/applications">Add one</Link> to fill the
        calendar.
      </Alert>
    );
  }
  const unread = enabled?.filter((app) => !app.lastSuccessAt).map((app) => app.name);
  return unread?.length ? (
    <Alert tone="warning">
      Not read yet, so not shown here: {unread.join(', ')}. See{' '}
      <Link to="/system/status">Status</Link>.
    </Alert>
  ) : null;
}
