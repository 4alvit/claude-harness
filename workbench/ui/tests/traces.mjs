/** One trace file name per scenario, shared by the suite and its acceptance wrapper. */
import { createHash } from 'node:crypto';

export const traceName = (name) => 'workbench-' + createHash('sha256').update(name).digest('hex').slice(0, 16) + '.zip';
