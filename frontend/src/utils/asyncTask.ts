export async function runUiTask(
  task: () => Promise<void>,
  onError: (message: string) => void,
  fallbackMessage: string,
): Promise<boolean> {
  try {
    await task();
    return true;
  } catch (err) {
    onError(err instanceof Error ? err.message : fallbackMessage);
    return false;
  }
}

export async function runMutationAndRefresh(
  mutation: () => Promise<void>,
  onMutated: () => void,
  refresh: () => Promise<void>,
  onError: (message: string) => void,
  fallbackMessage: string,
): Promise<boolean> {
  try {
    await mutation();
  } catch (err) {
    onError(err instanceof Error ? err.message : fallbackMessage);
    return false;
  }

  onMutated();
  try {
    await refresh();
  } catch (err) {
    onError(err instanceof Error ? err.message : fallbackMessage);
    return false;
  }
  return true;
}
