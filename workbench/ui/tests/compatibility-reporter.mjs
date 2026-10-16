/** Machine-readable test results, including failures in fixture cleanup hooks. */
export default async function* reporter(events) {
  for await (const event of events) {
    if (event.type === 'test:pass' || event.type === 'test:fail') {
      yield JSON.stringify({ type: event.type, name: event.data.name,
        skip: Boolean(event.data.skip), todo: Boolean(event.data.todo),
        error: String(event.data.details?.error?.stack || event.data.details?.error || '') }) + '\n';
    } else if (event.type === 'test:stderr' || event.type === 'test:diagnostic') {
      yield JSON.stringify({ type: event.type, message: event.data.message }) + '\n';
    }
  }
}
