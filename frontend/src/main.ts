/*
 * frontend/src/main.ts
 * Module purpose: TypeScript source for the contract review frontend. Keep exports typed and side effects explicit.
 */

import { createApp } from "vue";
import App from "./App.vue";
import { createAppRouter } from "./router";
import "./styles.css";

const router = createAppRouter();
const app = createApp(App);
app.use(router);
// Wait for the initial navigation so deep links (e.g. #/rules/library) render
// the target page directly instead of flashing the workbench first.
void router.isReady().then(() => app.mount("#app"));
