import { ApiError } from '../../services/api-error';

/**
 * What the wizard says about things the installer names with identifiers. Both tables are presentation: an identifier
 * the installer adds later has no entry and falls back to a plain rendering, so nothing here has to be in step with it.
 */

const STEP_LABELS: Readonly<Record<string, string>> = {
  'resolve-target': 'Checking the chosen disk',
  'find-source': 'Finding the system to copy',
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
  const known = STEP_LABELS[name];
  if (known !== undefined) {
    return known;
  }
  const words = name.replace(/[-_]+/g, ' ').trim();
  return words === '' ? 'Working' : `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

const REFUSALS: Readonly<Record<string, string>> = {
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
  const known = reason === null ? undefined : REFUSALS[reason];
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
}

/** What to tell the user when starting the installation did not work, from whatever the failure was. */
export function describeStartFailure(error: unknown): Refusal {
  if (!(error instanceof ApiError)) {
    return { text: 'Something went wrong in this page. Nothing was started.', chooseDiskAgain: false };
  }
  switch (error.kind) {
    case 'http':
      if (error.code === 'install_refused') {
        const reason = error.reason;
        return {
          text: refusalText(reason, error.detail),
          chooseDiskAgain: reason !== null && reason in REFUSALS && !NOT_ABOUT_THE_DISK.includes(reason),
        };
      }
      if (error.code === 'install_wrong_phase') {
        return { text: 'An installation has already started. This page shows how far it is.', chooseDiskAgain: false };
      }
      return { text: 'The installer service could not start the installation.', chooseDiskAgain: false };
    case 'unauthorized':
      return { text: 'This window has no valid session with the installer service.', chooseDiskAgain: false };
    default:
      return {
        text: 'The installer service did not answer. If it has started, this page will show it.',
        chooseDiskAgain: false,
      };
  }
}
