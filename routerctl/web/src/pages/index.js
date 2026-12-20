// The pages in the side menu, in order. A page is a Svelte component that takes no props and talks to the server through
// `run()` from lib/state.svelte.js. Add one here and it appears in the menu.
import Plug from '@lucide/svelte/icons/plug';
import Network from '@lucide/svelte/icons/network';
import Box from '@lucide/svelte/icons/box';
import Terminal from '@lucide/svelte/icons/terminal';
import Folder from '@lucide/svelte/icons/folder';
import ScrollText from '@lucide/svelte/icons/scroll-text';
import ShieldCheck from '@lucide/svelte/icons/shield-check';
import Connection from './Connection.svelte';
import Router from './Router.svelte';
import Sandboxes from './Sandboxes.svelte';
import TerminalPage from './Terminal.svelte';
import Files from './Files.svelte';
import Logs from './Logs.svelte';
import Admin from './Admin.svelte';

export const pages = [
  { id: 'connection', label: 'Connection', icon: Plug, component: Connection },
  { id: 'router', label: 'Router', icon: Network, component: Router },
  { id: 'sandboxes', label: 'Sandboxes', icon: Box, component: Sandboxes },
  { id: 'terminal', label: 'Terminal', icon: Terminal, component: TerminalPage },
  { id: 'files', label: 'Files', icon: Folder, component: Files },
  { id: 'logs', label: 'Logs', icon: ScrollText, component: Logs },
  { id: 'admin', label: 'Admin', icon: ShieldCheck, component: Admin },
];
