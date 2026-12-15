// Refresh observed state without model calls. An open inspector stays responsive;
// a quiet overview does not need a full state read every three seconds.
const active = new Set(['queued', 'pending', 'starting', 'running', 'planning', 'creating', 'stopping', 'cancelling', 'canceling']);
export function stateRefreshDelay({ authenticated, visible, failures = 0, inspecting = false, state = {} }) {
  if (!authenticated || !visible) return null;
  if (failures > 0) return Math.min(30000, 3000 * 2 ** Math.min(failures, 4));
  const busy = ['jobs', 'plans', 'captains'].some((key) =>
    (state[key] || []).some((item) => active.has(item.status || item.state))) ||
    (state.environments || []).some((item) => ['creating', 'starting', 'stopping'].includes(item.status || item.state)) ||
    (state.terminals || []).some((item) => (item.status || item.state) === 'starting');
  return inspecting || busy ? 3000 : 15000;
}
