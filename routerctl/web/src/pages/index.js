// The pages in the side menu, in order. A page is a Svelte component that takes no props and talks to the server through
// `run()` from lib/state.svelte.js. Add one here and it appears in the menu.
import Plug from '@lucide/svelte/icons/plug';
import Network from '@lucide/svelte/icons/network';
import Connection from './Connection.svelte';
import Router from './Router.svelte';

export const pages = [
  { id: 'connection', label: 'Connection', icon: Plug, component: Connection },
  { id: 'router', label: 'Router', icon: Network, component: Router },
];
