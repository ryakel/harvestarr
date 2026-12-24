import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import {
  faCircleCheck,
  faCircleInfo,
  faTriangleExclamation,
} from '@fortawesome/free-solid-svg-icons';
import { useState } from 'react';
import { type Finding, useManaged } from '../api';
import { episodeNumber, formatRelative, nextStep, statusOf } from '../format';
import { Label, Modal } from '../Components/ui';
import { AddItem } from '../Library/AddItem';

const ICONS = { ok: faCircleCheck, info: faCircleInfo, warning: faTriangleExclamation };

export function FindingDetails({ finding, onClose }: { finding: Finding; onClose: () => void }) {
  const [adding, setAdding] = useState(false);
  const applications = useManaged('radarr').filter((app) => app.id === finding.applicationId);
  const tmdbId = Number(finding.externalIds.tmdb);
  const canAdd = finding.reason === 'notInLibrary' && tmdbId > 0 && applications.length > 0;
  if (adding) {
    return <AddItem applications={applications} tmdbId={tmdbId} onClose={onClose} />;
  }
  const status = statusOf(finding);
  const title =
    finding.kind === 'episode'
      ? `${finding.groupTitle} - ${episodeNumber(finding)} - ${finding.title}`
      : `${finding.title}${finding.year ? ` (${finding.year})` : ''}`;
  return (
    <Modal
      title={title}
      onClose={onClose}
      footer={
        <>
          {finding.link && !canAdd && (
            <a className="button push-left" href={finding.link} target="_blank" rel="noreferrer">
              {finding.reason === 'notInLibrary' ? 'Add' : 'Open'} in {finding.applicationName}
            </a>
          )}
          <button type="button" className="button" onClick={onClose}>
            Close
          </button>
          {canAdd && (
            <button
              type="button"
              className="button button-primary"
              onClick={() => setAdding(true)}
            >
              Add to {finding.applicationName}
            </button>
          )}
        </>
      }
    >
      <p>
        <Label tone={status.tone}>{status.text}</Label> {finding.explanation}
      </p>
      {finding.requestedBy.length > 0 && (
        <p>Requested in Seerr by {finding.requestedBy.join(', ')}.</p>
      )}
      <h3>What Harvestarr checked</h3>
      <dl className="evidence">
        {finding.evidence.map((item) => (
          <div key={item.label}>
            <dt>
              <FontAwesomeIcon
                icon={ICONS[item.verdict]}
                className={`verdict-${item.verdict}`}
                fixedWidth
              />
              {item.label}
            </dt>
            <dd>{item.value}</dd>
          </div>
        ))}
      </dl>
      <h3>What you can do</h3>
      <p>{nextStep(finding)}</p>
      <p className="muted">
        Last checked {formatRelative(finding.lastSeenAt)}, first
        seen {formatRelative(finding.firstSeenAt)}.
      </p>
    </Modal>
  );
}
