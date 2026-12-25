import '@testing-library/jest-dom/vitest';
import { cleanup, configure } from '@testing-library/react';
import { afterEach } from 'vitest';

// How long `findBy...` and `waitFor` look for what they wait for: only a test that hangs takes this long. The library's own
// limit is one second. When a busy machine pauses the tests once for longer than that, it is over before the page gets a turn.
configure({ asyncUtilTimeout: 10_000 });

afterEach(cleanup);
