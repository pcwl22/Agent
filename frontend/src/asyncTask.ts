export async function runUiTask(
  task: () => Promise<unknown>,
  reportError: (message: string) => void,
  fallbackMessage: string,
): Promise<boolean> {
  try {
    await task();
    return true;
  } catch (error) {
    reportError(error instanceof Error ? error.message : fallbackMessage);
    return false;
  }
}

export async function runMutationAndRefresh(
  mutate: () => Promise<unknown>,
  onMutated: () => void,
  refresh: () => Promise<unknown>,
  reportError: (message: string) => void,
  fallbackMessage: string,
): Promise<void> {
  await runUiTask(
    async () => {
      await mutate();
      onMutated();
      await refresh();
    },
    reportError,
    fallbackMessage,
  );
}
