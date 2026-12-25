import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import {
  type Action,
  type Application,
  type Found,
  request,
  useAddChoices,
  useLookup,
} from '../api';
import { Alert, Label, Loading, Modal } from '../Components/ui';

const MONITOR = {
  radarr: [
    { value: 'all', label: 'Yes' },
    { value: 'none', label: 'No' },
  ],
  sonarr: [
    { value: 'all', label: 'All Episodes' },
    { value: 'future', label: 'Future Episodes' },
    { value: 'none', label: 'None' },
  ],
};

/** Finds something and adds it. With `tmdbId`, it is already known what. */
export function AddItem({
  applications,
  tmdbId,
  onClose,
}: {
  applications: Application[]; // of one kind, and not empty
  tmdbId?: number;
  onClose: () => void;
}) {
  const [application, setApplication] = useState(applications[0]!);
  const [text, setText] = useState('');
  const [term, setTerm] = useState(tmdbId ? `tmdb:${tmdbId}` : '');
  const [picked, setPicked] = useState<Found | null>(null);
  const { data, error, isFetching } = useLookup(application.id, term);
  const noun = application.kind === 'radarr' ? 'Movie' : 'Series';
  const known = tmdbId ? data?.find((row) => !row.inLibrary) : undefined;
  if (known && !picked) {
    setPicked(known); // and keep it, because once added it is found as something you have
  }
  if (picked) {
    return (
      <Choose
        application={application}
        item={picked}
        onBack={tmdbId ? undefined : () => setPicked(null)}
        onClose={onClose}
      />
    );
  }
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setTerm(text.trim());
  };
  return (
    <Modal
      title={`Add ${noun}`}
      onClose={onClose}
      footer={
        <button type="button" className="button" onClick={onClose}>
          Cancel
        </button>
      }
    >
      {!tmdbId && (
        <form className="search-row" onSubmit={submit}>
          <input
            type="search"
            autoFocus
            required
            placeholder={noun === 'Movie' ? 'Title, or tmdb:603' : 'Title, or tvdb:78874'}
            aria-label={`Search for a ${noun.toLowerCase()} to add`}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          {applications.length > 1 && (
            <select
              aria-label="Add to"
              value={application.id}
              onChange={(event) =>
                setApplication(applications.find((app) => app.id === Number(event.target.value))!)
              }
            >
              {applications.map((app) => (
                <option key={app.id} value={app.id}>
                  {app.name}
                </option>
              ))}
            </select>
          )}
          <button type="submit" className="button button-primary" disabled={isFetching}>
            Search
          </button>
        </form>
      )}
      {error && <Alert tone="danger">{error.message}</Alert>}
      {isFetching && <Loading />}
      {!isFetching && data && data.length === 0 && <Alert tone="info">Nothing found</Alert>}
      {!isFetching && tmdbId && data?.some((row) => row.inLibrary) && (
        <Alert tone="info">{application.name} already has it. Scan again to see that here.</Alert>
      )}
      {!isFetching && !tmdbId && data && data.length > 0 && (
        <ul className="found">
          {data.map((row) => (
            <li key={row.externalId}>
              <button type="button" disabled={row.inLibrary} onClick={() => setPicked(row)}>
                <strong>{row.title}</strong> <span className="muted">{row.year}</span>{' '}
                {row.inLibrary && <Label tone="success">In Your Library</Label>}
                {row.overview && <span className="found-overview">{row.overview}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  );
}

function Choose({
  application,
  item,
  onBack,
  onClose,
}: {
  application: Application;
  item: Found;
  onBack?: () => void;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const { data, error } = useAddChoices(application.id);
  const [changed, setChanged] = useState<{
    profileId?: number;
    folder?: string;
    monitor?: string;
  }>({});
  const [search, setSearch] = useState(false);
  const choice = {
    profileId: changed.profileId ?? data?.profileId ?? undefined,
    folder: changed.folder ?? data?.folder ?? undefined,
    monitor: changed.monitor ?? data?.monitor ?? 'all',
  };
  const add = useMutation({
    mutationFn: () =>
      request<Action>('POST', 'library', {
        applicationId: application.id,
        externalId: item.externalId,
        ...choice,
        search: search && choice.monitor !== 'none',
      }),
    onSuccess: () => client.invalidateQueries(),
  });
  const done = add.data && ['sent', 'unknown'].includes(add.data.status);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    add.mutate();
  };
  const movie = application.kind === 'radarr';
  return (
    <Modal
      title={`Add ${item.title}${item.year ? ` (${item.year})` : ''}`}
      onClose={onClose}
      footer={
        <>
          {onBack && !done && (
            <button type="button" className="button push-left" onClick={onBack}>
              Back
            </button>
          )}
          <button type="button" className="button" onClick={onClose}>
            {done ? 'Close' : 'Cancel'}
          </button>
          {!done && (
            <button
              type="submit"
              form="add-item"
              className="button button-primary"
              disabled={!data || add.isPending}
            >
              {add.isPending ? 'Adding…' : `Add to ${application.name}`}
            </button>
          )}
        </>
      }
    >
      {item.overview && <p className="muted">{item.overview}</p>}
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      {data && !done && (
        <form id="add-item" onSubmit={submit}>
          <label className="field">
            <span>Quality Profile</span>
            <select
              required
              value={choice.profileId ?? ''}
              onChange={(event) =>
                setChanged({ ...changed, profileId: Number(event.target.value) })
              }
            >
              <option value="" disabled>
                Choose one
              </option>
              {data.profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>
                  {profile.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Folder</span>
            <select
              required
              value={choice.folder ?? ''}
              onChange={(event) => setChanged({ ...changed, folder: event.target.value })}
            >
              <option value="" disabled>
                Choose one
              </option>
              {data.folders.map((folder) => (
                <option key={folder}>{folder}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Monitor</span>
            <select
              value={choice.monitor}
              onChange={(event) => setChanged({ ...changed, monitor: event.target.value })}
            >
              {MONITOR[application.kind].map(({ value, label }) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <small>These choices are remembered for the next one</small>
          </label>
          {application.allowSearch && choice.monitor !== 'none' && (
            <label className="check">
              <input
                type="checkbox"
                checked={search}
                onChange={(event) => setSearch(event.target.checked)}
              />
              Search for {movie ? 'it' : 'missing episodes'} now
            </label>
          )}
        </form>
      )}
      {add.error && <Alert tone="danger">{add.error.message}</Alert>}
      {add.data && (
        <Alert tone={add.data.status === 'sent' ? 'success' : 'warning'}>
          {add.data.message}
        </Alert>
      )}
    </Modal>
  );
}
