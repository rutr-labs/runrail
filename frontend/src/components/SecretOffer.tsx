import { useState, type ReactNode } from 'react';
import { KeyRound } from 'lucide-react';
import { api, post } from '../api';
import { useCan } from '../auth';
import { useToast } from './toast';
import {
  envCandidates, replaceEnvValue, secretNameFor, secretReference, webhookIsCredential,
  type EnvFormat,
} from '../secrets';

/* ─── Move to a secret ─────────────────────────────────────
   A webhook address, or an environment value called something like
   API_TOKEN, is a credential sitting in plain text. One click saves it as a
   secret and leaves a reference in its place. The secret is made available
   to nothing on its own: it is used where it is referred to, so it does not
   also land in every task's environment.

   The secret is saved at once; the field it came from is saved with the
   form, as usual. If the form is cancelled, the secret is still there, in
   Settings, unused. */

interface Listing { variables: { name: string; project_id: number | null }[] }

/** Saves `value` as a new secret named after `hint`; the reference to put in its place. */
function useMoveToSecret() {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const move = async (hint: string, value: string): Promise<string | null> => {
    setBusy(true);
    try {
      const listing = await api<Listing>('/variables');
      const taken = listing.variables.filter(v => v.project_id == null).map(v => v.name);
      const name = secretNameFor(hint, taken);
      await post('/variables', {
        name, value, secret: true, available_to: { everything: false },
        description: 'Moved from a plain value',
      });
      toast(`Saved as the secret ${name}`);
      return secretReference(name);
    } catch (caught) {
      toast(caught instanceof Error ? caught.message : 'Could not save the secret', 'error');
      return null;
    } finally { setBusy(false); }
  };
  return { move, busy };
}

function Offer({ children, onMove, busy }: { children: ReactNode; onMove: () => void; busy: boolean }) {
  return (
    <small className="secret-offer">
      <KeyRound size={11} aria-hidden="true" /> {children}{' '}
      <button type="button" className="text-button" disabled={busy} onClick={onMove}>
        {busy ? 'Saving…' : 'Move to a secret'}
      </button>
    </small>
  );
}

/** A webhook address field that offers to keep the address in a secret.
 *  Controlled when given `value` and `onChange`, otherwise it holds its own
 *  text and is read from the form by `name`. `hint` names the secret. */
export function WebhookInput({ name, id, value, defaultValue = '', onChange, onMoved, hint, placeholder, disabled }: {
  name?: string; id?: string; value?: string; defaultValue?: string; onChange?: (next: string) => void;
  /** Called with the reference once the address has been moved. */
  onMoved?: (reference: string) => void;
  hint: string; placeholder?: string; disabled?: boolean;
}) {
  const [own, setOwn] = useState(defaultValue);
  const text = value ?? own;
  const set = (next: string) => { setOwn(next); onChange?.(next); };
  const can = useCan();
  const { move, busy } = useMoveToSecret();
  const offer = can('full') && !disabled && webhookIsCredential(text);
  const moveIt = async () => {
    const reference = await move(hint, text.trim());
    if (reference) { set(reference); onMoved?.(reference); }
  };
  return (
    <>
      {/* Text, not a URL field: a reference to a secret is not a URL. */}
      <input name={name} id={id} type="text" inputMode="url" autoComplete="off" spellCheck={false} value={text}
             disabled={disabled} placeholder={placeholder} onChange={e => set(e.target.value)} />
      {offer && <Offer onMove={moveIt} busy={busy}>Anyone with this address can post to it.</Offer>}
    </>
  );
}

/** An environment-variables textarea that offers to move each value that
 *  looks like a credential into a secret. Read from the form by `name`. */
export function EnvVarsInput({ name, defaultValue, format, placeholder, className }: {
  name: string; defaultValue: string; format: EnvFormat; placeholder?: string; className?: string;
}) {
  const [text, setText] = useState(defaultValue);
  const can = useCan();
  const { move, busy } = useMoveToSecret();
  const candidates = can('full') ? envCandidates(text, format) : [];
  const moveOne = async (key: string, value: string) => {
    const reference = await move(key, value);
    if (reference) setText(current => replaceEnvValue(current, format, key, reference));
  };
  return (
    <>
      <textarea className={className} name={name} value={text} placeholder={placeholder} spellCheck={false}
                onChange={e => setText(e.target.value)} />
      {candidates.map(candidate => (
        <Offer key={candidate.key} busy={busy} onMove={() => void moveOne(candidate.key, candidate.value)}>
          <code>{candidate.key}</code> looks like a credential.
        </Offer>
      ))}
    </>
  );
}
