<script setup>
defineProps({ name: String, size: { type: [Number, String], default: 20 } })
const paths = {
  plus: 'M12 4v16M4 12h16',
  back: 'm15 5-7 7 7 7',
  grid: 'M3 3h7v7H3Zm11 0h7v7h-7ZM3 14h7v7H3Zm11 0h7v7h-7Z',
  chip: 'M9 3v2m6-2v2M9 19v2m6-2v2M3 9h2m-2 6h2m14-6h2m-2 6h2M7 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Zm2 4h6v6H9Z',
  home: 'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-6v-7h-4v7H4a1 1 0 0 1-1-1Z',
  search: 'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z',
  calendar: 'M8 2v4m8-4v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14H3V6a2 2 0 0 1 2-2ZM7 14h3m4 0h3m-10 4h3',
  activity: 'M3 12h4l3-8 4 16 3-8h4',
  queue: 'M9 5h12M9 12h12M9 19h12M3 4h1v2H3Zm0 7h1v2H3Zm0 7h1v2H3Z',
  bell: 'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9ZM10 21h4',
  history: 'M3 4v5h5M3 9a9 9 0 1 1 1 9m8-12v6l4 2',
  team: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-3.9M15 3.1a4 4 0 0 1 0 7.8M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
  server: 'M4 3h16v7H4Zm0 11h16v7H4ZM8 6.5h.01M8 17.5h.01M12 6.5h5m-5 11h5',
  tool: 'm14 6 4 4M5 21l-2-2L15 7l-1-4a6 6 0 0 1 7 7l-4-1Z',
  shield: 'M12 2 3 6v6c0 5 9 10 9 10s9-5 9-10V6Zm-4 10 3 3 5-6',
  check: 'm5 12 4 4L19 6',
  close: 'm6 6 12 12M6 18 18 6',
  refresh: 'M20 7V3l-3 3a8 8 0 1 0 3 10M20 3h-5',
  logout: 'M9 3H3v18h6m6-14 5 5-5 5M8 12h12',
  menu: 'M3 6h18M3 12h18M3 18h18',
  chevron: 'm9 5 7 7-7 7',
  info: 'M12 11v6m0-10v.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',
  eye: 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  eyeOff: 'm3 3 18 18M10.6 5.1A12 12 0 0 1 12 5c6.5 0 10 7 10 7a16 16 0 0 1-3.2 4.2M6.1 6.1A20 20 0 0 0 2 12s3.5 7 10 7a12 12 0 0 0 5.3-1.3M10 10a2.8 2.8 0 0 0 4 4',
}
</script>
<template><svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="paths[name] || paths.chip" /></svg></template>
