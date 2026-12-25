import './StartingView.css';

/**
 * The main surface until the backend has said whether this is an installation medium or an installed system. On a slow
 * computer that takes a while, and either of the two pages would be wrong on the other system: the assistant's page on the
 * installation medium reads as if there were no installer.
 */
export function StartingView() {
  return (
    <main className="starting" aria-label="Starting">
      <p role="status">Starting. On a slow computer this takes a moment.</p>
    </main>
  );
}
