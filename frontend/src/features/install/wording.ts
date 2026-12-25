import { ApiError } from '../../services/api-error';

/**
 * What the wizard says about things the installer names with identifiers. Both tables are presentation: an identifier
 * the installer adds later has no entry and falls back to a plain rendering, so nothing here has to be in step with it.
 */

type Wording = Readonly<Record<string, string>>;

/** The entry for `key`, or undefined. Not a plain index: `constructor` and the like are "in" every object. */
function lookUp(table: Wording, key: string): string | undefined {
  return Object.hasOwn(table, key) ? table[key] : undefined;
}

const STEP_LABELS: Wording = {
  'resolve-target': 'Checking the chosen disk',
  'find-source': 'Finding the system to copy',
  'check-account': 'Checking the account name',
  'prepare-recovery-key': 'Making the recovery key',
  wipe: 'Clearing the disk',
  partition: 'Dividing the disk',
  'verify-layout': 'Checking the layout',
  'luks-format': 'Setting up encryption',
  'luks-recovery-key': 'Adding the recovery key',
  'luks-verify': 'Checking the encryption',
  'luks-open': 'Unlocking the new disk',
  mkfs: 'Creating file systems',
  'identify-filesystems': 'Reading the new file systems',
  mount: 'Mounting the new disk',
  'copy-system': 'Copying the system',
  'configure-files': 'Writing settings',
  'chroot-mounts': 'Preparing the new system',
  'remove-live-session': 'Removing the live session',
  accounts: 'Creating your account',
  'machine-id': 'Giving the system its own identity',
  initramfs: 'Building the start-up image',
  bootloader: 'Installing the boot loader',
  'verify-installation': 'Checking the result',
  close: 'Locking the new disk',
  after: 'Finishing',
  rollback: 'Undoing what was done',
};

/** A step's name as a person reads it. */
export function stepLabel(name: string): string {
  const known = lookUp(STEP_LABELS, name);
  if (known !== undefined) {
    return known;
  }
  const words = name.replace(/[-_]+/g, ' ').trim();
  return words === '' ? 'Working' : `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

const REFUSALS: Wording = {
  'live-medium': 'This is the disk the system started from.',
  mounted: 'This disk is in use.',
  swap: 'This disk is in use as swap space.',
  'active-mapping': 'This disk is in use by another system (an encrypted or RAID volume).',
  'too-small': 'This disk is too small for the system.',
  partition: 'This is a partition, not a whole disk.',
  'mapper-device': 'This is a volume, not a disk.',
  'read-only': 'This disk is read-only.',
  'not-found': 'This disk is not there any more. Choose again.',
  'not-a-disk': 'This is not a disk.',
  'not-a-block-device': 'This is not a disk.',
  unreadable: 'This disk could not be examined.',
  'size-changed': 'The disk is not the size that was shown. Choose it again.',
  'confirmation-mismatch': 'The name typed does not match the disk.',
  'invalid-input': 'The details were not accepted.',
  unavailable: 'The installer could not do that just now.',
};

/**
 * Why the installer said no. The table gives the sentence for an identifier it knows; the installer's own line of
 * detail is kept for the rest and, for a known one, added after it when it says more (a name that must be changed).
 */
export function refusalText(reason: string | null, detail: string | null): string {
  const known = reason === null ? undefined : lookUp(REFUSALS, reason);
  if (known === undefined) {
    return detail ?? 'The installer refused this.';
  }
  return reason === 'invalid-input' && detail !== null ? `${known} ${cleanPlanDetail(detail)}` : known;
}

/** The installer prefixes a plan problem with "invalid plan: "; a person does not need to read that. */
function cleanPlanDetail(detail: string): string {
  return detail.replace(/^invalid plan:\s*/i, '');
}

/** What to call a disk: the name its hardware reports, or just "Disk" when it reports none (a virtual disk often does not). */
export function diskTitle(model: string): string {
  return model === '' ? 'Disk' : model;
}

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;

/** A size the way a disk is sold and the installer reports it: binary units, one decimal. */
export function formatSize(bytes: number): string {
  if (bytes >= GIB) {
    return `${(bytes / GIB).toFixed(1)} GiB`;
  }
  return `${Math.max(1, Math.round(bytes / MIB))} MiB`;
}

/** Reasons that say the disk itself is the problem (as opposed to the details typed): the way out is to choose again. */
const NOT_ABOUT_THE_DISK: readonly string[] = ['invalid-input', 'unavailable'];

export interface Refusal {
  /** The sentence to show. */
  text: string;
  /** Whether the choice of disk has to be made again (the disk changed or cannot be used). */
  chooseDiskAgain: boolean;
  /** Whether the installation may be running all the same: nobody said no, the answer just did not arrive. */
  mayHaveStarted: boolean;
}

/** A failure that settles it: nothing was started. */
function notStarted(text: string, chooseDiskAgain = false): Refusal {
  return { text, chooseDiskAgain, mayHaveStarted: false };
}

const NO_ANSWER: Refusal = {
  text: 'The installer service did not answer. If it has started, this page will show it.',
  chooseDiskAgain: false,
  mayHaveStarted: true,
};

/** What to tell the user when starting the installation did not work, from whatever the failure was. */
export function describeStartFailure(error: unknown): Refusal {
  if (!(error instanceof ApiError)) {
    return notStarted('Something went wrong in this page. Nothing was started.');
  }
  switch (error.kind) {
    case 'http':
      if (error.code === 'install_refused') {
        const { reason } = error;
        const aboutTheDisk =
          reason !== null && lookUp(REFUSALS, reason) !== undefined && !NOT_ABOUT_THE_DISK.includes(reason);
        return notStarted(refusalText(reason, error.detail), aboutTheDisk);
      }
      if (error.code === 'install_wrong_phase') {
        return notStarted('An installation has already started. This page shows how far it is.');
      }
      if (error.status !== null && error.status >= 500) {
        return NO_ANSWER; // the backend is there, but it did not hear back from the installer either
      }
      return notStarted('The installer service could not start the installation.');
    case 'unauthorized':
      return notStarted('This window has no valid session with the installer service.');
    default:
      return NO_ANSWER;
  }
}
