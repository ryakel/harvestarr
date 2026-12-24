import {
  faArrowsRotate,
  faBan,
  faCircleQuestion,
  faClock,
  faFilter,
  faPlus,
  faRotateLeft,
} from '@fortawesome/free-solid-svg-icons';
import { useState } from 'react';
import { type Finding, useCollections, useExclude, useManaged, useScan, useTasks } from '../api';
import {
  Alert,
  IconButton,
  Label,
  Loading,
  Monitored,
  PageContent,
  Toolbar,
  ToolbarButton,
  ToolbarMenu,
} from '../Components/ui';
import { formatDate, statusOf } from '../format';
import { useStored } from '../preferences';
import { AddItem } from '../Library/AddItem';
import { FindingDetails } from './FindingDetails';
import { Empty } from './Missing';
import { Snooze, type Snoozing } from './Snooze';

const FILTERS = [
  { value: 'all', label: 'All' },
  { value: 'monitored', label: 'Monitored' },
  { value: 'unmonitored', label: 'Unmonitored' },
  { value: 'excluded', label: 'Excluded or Snoozed' },
];

export function Collections() {
  const [filter, setFilter] = useStored('collection.filter', 'all');
  const [open, setOpen] = useState<Finding | null>(null);
  const [adding, setAdding] = useState<Finding | null>(null);
  const managed = useManaged('radarr');
  const { data, error } = useCollections(filter);
  const { data: tasks } = useTasks();
  const scan = useScan();
  const exclude = useExclude();
  const [snoozing, setSnoozing] = useState<Snoozing | null>(null);

  return (
    <PageContent
      title="Incomplete Collections"
      toolbar={
        <Toolbar
          left={
            <ToolbarButton
              icon={faArrowsRotate}
              label="Scan Now"
              busy={scan.isPending || tasks?.some((task) => task.running)}
              onClick={() => scan.mutate({})}
            />
          }
          right={
            <ToolbarMenu
              icon={faFilter}
              label="Filter"
              choices={FILTERS}
              value={filter}
              changed={filter !== 'all'}
              onChange={setFilter}
            />
          }
        />
      }
    >
      {exclude.error && <Alert tone="danger">{exclude.error.message}</Alert>}
      {error && <Alert tone="danger">Error loading collections: {error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Empty noun="collections" filtered={filter !== 'all'} />}
      {data?.map((collection) => (
        <section key={`${collection.applicationId}:${collection.key}`} className="collection">
          <header>
            <Monitored value={collection.monitored} />
            <h2>{collection.title}</h2>
            {collection.snoozedUntil && (
              <Label>Snoozed Until {formatDate(collection.snoozedUntil)}</Label>
            )}
            {!collection.excluded && (
              <IconButton
                icon={faClock}
                label={`Snooze ${collection.title}`}
                onClick={() =>
                  setSnoozing({
                    title: collection.title,
                    groups: [[collection.applicationId, collection.key]],
                  })
                }
              />
            )}
            <IconButton
              icon={collection.excluded ? faRotateLeft : faBan}
              label={`${collection.excluded ? 'Restore' : 'Exclude'} ${collection.title}`}
              disabled={exclude.isPending}
              onClick={() =>
                exclude.mutate({
                  exclude: !collection.excluded,
                  groups: [[collection.applicationId, collection.key]],
                })
              }
            />
          </header>
          <div className="collection-progress">
            <progress
              value={collection.owned}
              max={collection.total}
              aria-label={`${collection.owned} of ${collection.total} movies in your library`}
            />
            <span>
              {collection.owned} / {collection.total}
            </span>
          </div>
          <ul>
            {collection.missing.map((movie) => {
              const { text, tone } = statusOf(movie);
              return (
                <li key={movie.id}>
                  <button type="button" className="link" onClick={() => setOpen(movie)}>
                    {movie.title}
                  </button>
                  <span className="muted">{movie.year}</span>
                  <Label tone={tone}>{text}</Label>
                  {movie.reason === 'notInLibrary' && <Label>Not in Radarr</Label>}
                  {movie.evidence.some((item) => item.label === 'Exclusions') && (
                    <Label tone="info">Excluded in Radarr</Label>
                  )}
                  {movie.reason === 'notInLibrary' &&
                    movie.externalIds.tmdb &&
                    managed.some((app) => app.id === movie.applicationId) && (
                      <IconButton
                        icon={faPlus}
                        label={`Add ${movie.title}`}
                        onClick={() => setAdding(movie)}
                      />
                    )}
                  <IconButton
                    icon={faCircleQuestion}
                    label={`Why is ${movie.title} missing?`}
                    onClick={() => setOpen(movie)}
                  />
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      {snoozing && <Snooze items={snoozing} onClose={() => setSnoozing(null)} />}
      {adding && (
        <AddItem
          applications={managed.filter((app) => app.id === adding.applicationId)}
          tmdbId={Number(adding.externalIds.tmdb)}
          onClose={() => setAdding(null)}
        />
      )}
      {open && <FindingDetails finding={open} onClose={() => setOpen(null)} />}
    </PageContent>
  );
}
