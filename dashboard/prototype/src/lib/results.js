// The rows of an action's result (backend spmdash/actions.py), each with the file it is about. A file that failed is
// still in the lists, with its name. A file that was moved has already left them (the backend hides it until the next
// scan), so it has no name here and takes its size from the result itself.

const bytesOf = (v) => (Number.isFinite(Number(v)) && v !== null && v !== '' ? Number(v) : 0);

export function actionResults(results, findingsById) {
  return results.map((r) => ({
    f: findingsById.get(r.id) || { id: r.id, name: 'A file', size: bytesOf(r.size) },
    ok: r.ok === true,
    reason: r.ok ? undefined : r.reason,
  }));
}
