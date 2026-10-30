<template>
  <section v-if="basis?.length" class="legal-basis-list" aria-label="法律与制度依据">
    <strong>法律与制度依据</strong>
    <article v-for="(item, index) in basis" :key="index">
      <small>{{ item.source }} · {{ item.section }}</small>
      <blockquote>{{ item.excerpt }}</blockquote>
    </article>
  </section>
</template>
<script setup lang="ts">
import type { Finding } from "../types";
defineProps<{ basis: Finding["legal_basis"] }>();
</script>
