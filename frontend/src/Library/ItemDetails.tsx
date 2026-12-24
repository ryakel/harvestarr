import { useState } from 'react';
import { type Finding, type LibraryItem, useLibraryItem, useManaged } from '../api';
import { Alert, Label, Loading, Modal } from '../Components/ui';
import { formatDate, libraryStatus, releaseDay, statusOf } from '../format';
import { FindingDetails } from '../Wanted/FindingDetails';
import { RemoveItem } from './RemoveItem';

export function ItemDetails({ item, onClose }: { item: LibraryItem; onClose: () => void }) {
  const [finding, setFinding] = useState<Finding | null>(null);
  const [removing, setRemoving] = useState(false);
  const managed = useManaged(item.kind === 'movie' ? 'radarr' : 'sonarr');
  const { data, error } = useLibraryItem(item.id);
  if (removing) {
    return <RemoveItem item={item} onBack={() => setRemoving(false)} onClose={onClose} />;
  }
  if (finding) {
    return <FindingDetails finding={finding} onClose={() => setFinding(null)} />;
  }
  const current = data?.item ?? item;
  const { text, tone } = libraryStatus(current);
  const seasons = [...new Set(data?.findings.map((row) => row.season))];
  return (
    <Modal
      title={`${current.title}${current.year ? ` (${current.year})` : ''}`}
      onClose={onClose}
      footer={
        <>
          {current.link && (
            <a className="button push-left" href={current.link} target="_blank" rel="noreferrer">
              Open in {current.applicationName}
            </a>
          )}
          {managed.some((app) => app.id === current.applicationId) && (
            <button type="button" className="button" onClick={() => setRemoving(true)}>
              Remove
            </button>
          )}
          <button type="button" className="button" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <p>
        <Label tone={tone}>{text}</Label> {!current.monitored && <Label>Unmonitored</Label>}{' '}
        {current.kind === 'movie'
          ? current.owned
            ? `${current.applicationName} has a file for it.`
            : `${current.applicationName} has no file for it.`
          : `${current.owned} of ${current.total} episodes, without specials.`}
        {current.addedAt && ` Added ${formatDate(current.addedAt)}.`}
      </p>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      {data && current.kind === 'series' && data.findings.length === 0 && (
        <p>No episode is missing.</p>
      )}
      {data && current.kind === 'movie' && data.findings[0] && (
        <button type="button" className="button" onClick={() => setFinding(data.findings[0] ?? null)}>
          Why is it missing?
        </button>
      )}
      {data &&
        current.kind === 'series' &&
        seasons.map((season) => (
          <section key={season}>
            <h3>{season === 0 ? 'Specials' : `Season ${season}`}</h3>
            <ul className="episodes">
              {data.findings
                .filter((row) => row.season === season)
                .map((row) => (
                  <li key={row.id}>
                    <span className="muted">{row.episode}</span>
                    <button type="button" className="link" onClick={() => setFinding(row)}>
                      {row.title}
                    </button>
                    <span className="muted">{formatDate(releaseDay(row))}</span>
                    <Label tone={statusOf(row).tone}>{statusOf(row).text}</Label>
                  </li>
                ))}
            </ul>
          </section>
        ))}
    </Modal>
  );
}
