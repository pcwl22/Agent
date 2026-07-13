import type { AuthMeResponse } from "./types";

export interface RuleAccess {
  localDevelopment: boolean;
  breakGlassAvailable: boolean;
  breakGlassArmed: boolean;
  canDirectEdit: boolean;
  canSaveVersion: boolean;
  canEvaluateCandidate: boolean;
}

export function resolveRuleAccess(
  identity: AuthMeResponse | null,
  breakGlassArmed: boolean,
): RuleAccess {
  const localDevelopment = identity?.local_development === true;
  const breakGlassAvailable = identity?.capabilities.rules_break_glass === true;
  return {
    localDevelopment,
    breakGlassAvailable,
    breakGlassArmed: breakGlassAvailable && breakGlassArmed,
    canDirectEdit: breakGlassAvailable && (localDevelopment || breakGlassArmed),
    canSaveVersion: identity?.capabilities.rules_version_write === true,
    canEvaluateCandidate: identity?.capabilities.iteration_evaluate === true,
  };
}
