import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { type Action, type LibraryItem, request } from '../api';
import { Alert, Modal } from '../Components/ui';

export function RemoveItem({
  item,
  onBack,
  onClose,
}: {
  item: LibraryItem;
  onBack: () => void;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [block, setBlock] = useState(false);
  const remove = useMutation({
    mutationFn: () => request<Action>('POST', `library/${item.id}/remove`, { block }),
    onSuccess: () =>
      // Not the item itself, which is gone.
      client.invalidateQueries({ predicate: ({ queryKey }) => queryKey[1] !== 'item' }),
  });
  const done = remove.data && ['sent', 'unknown'].includes(remove.data.status);
  return (
    <Modal
      title={`Remove ${item.title}?`}
      onClose={onClose}
      footer={
        done ? (
          <button type="button" className="button" onClick={onClose}>
            Close
          </button>
        ) : (
          <>
            <button type="button" className="button" onClick={onBack}>
              Cancel
            </button>
            <button
              type="button"
              className="button button-danger"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
            >
              {remove.isPending ? 'Removing…' : `Remove from ${item.applicationName}`}
            </button>
          </>
        )
      }
    >
      {!done && (
        <>
          <p>
            {item.applicationName} forgets this {item.kind === 'movie' ? 'movie' : 'series'} and
            its settings. Your files stay on disk.
          </p>
          <label className="check">
            <input
              type="checkbox"
              checked={block}
              onChange={(event) => setBlock(event.target.checked)}
            />
            Don&apos;t let lists add it again
          </label>
        </>
      )}
      {remove.error && <Alert tone="danger">{remove.error.message}</Alert>}
      {remove.data && (
        <Alert tone={remove.data.status === 'sent' ? 'success' : 'warning'}>
          {remove.data.message}
        </Alert>
      )}
    </Modal>
  );
}
