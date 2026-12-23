import { useExclude } from '../api';
import { Alert, Modal } from '../Components/ui';

const CHOICES = [
  { days: 1, label: '1 Day' },
  { days: 7, label: '1 Week' },
  { days: 30, label: '30 Days' },
  { days: 90, label: '90 Days' },
];

export interface Snoozing {
  title: string;
  findingIds?: number[];
  groups?: [number, string][];
}

export function Snooze(props: { items: Snoozing; onClose: () => void; onDone?: () => void }) {
  const { title, ...items } = props.items;
  const snooze = useExclude();
  return (
    <Modal title={`Snooze ${title}`} onClose={props.onClose}>
      <p>
        Hide it for a while. It comes back by itself if it is still missing. Until then, Harvestarr
        does not download it automatically. Nothing changes in Sonarr or Radarr.
      </p>
      <div className="choices">
        {CHOICES.map(({ days, label }) => (
          <button
            key={days}
            type="button"
            className="button"
            disabled={snooze.isPending}
            onClick={() =>
              snooze.mutate(
                { exclude: true, days, ...items },
                {
                  onSuccess: () => {
                    props.onDone?.();
                    props.onClose();
                  },
                }
              )
            }
          >
            {label}
          </button>
        ))}
      </div>
      {snooze.error && <Alert tone="danger">{snooze.error.message}</Alert>}
    </Modal>
  );
}
