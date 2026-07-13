export async function runUiTask(
  task: () => Promise<unknown>,
  reportError: (message: string) => void,
  fallbackMessage: string,
): Promise<void> {
  try {
    await task();
  } catch (error) {
    reportError(error instanceof Error ? error.message : fallbackMessage);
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
