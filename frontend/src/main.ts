/*
 * Application bootstrap: Pinia, TDesign Vue Next, Router, and initial theme application.
 */

import { createApp } from "vue";
import { createPinia } from "pinia";
import TDesign from "tdesign-vue-next";
import "tdesign-vue-next/es/style/index.css";

import App from "./App.vue";
import { createAppRouter } from "./router";
import { useSettingsStore } from "./stores/settings";
import "./styles/tokens.css";
import "./styles/app.css";

const pinia = createPinia();
const app = createApp(App);

app.use(pinia);
app.use(TDesign);

const settings = useSettingsStore(pinia);
settings.applyTheme();

const router = createAppRouter();
app.use(router);

void router.isReady().then(() => {
  app.mount("#app");
});
