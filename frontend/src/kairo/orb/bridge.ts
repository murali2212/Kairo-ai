// Host <-> custom orb HTML bridge (see frontend/ORB_CONTRACT.md).

import type { OrbState } from '../protocol/types';

export const ORB_ACTIONS = ['listen', 'open_dashboard', 'cancel'] as const;
export type OrbHtmlAction = (typeof ORB_ACTIONS)[number];

export interface OrbUpdate {
  source: 'kairo-host';
  type: 'update';
  state: OrbState;
  level: number;
  connected: boolean;
}

/** Script injected before the owner's HTML: defines ``window.kairoOrb``. */
export const BRIDGE_SCRIPT = `<script>(function(){
var handlers=[];var last={state:'idle',level:0,connected:false};
function api(){var o=window.kairoOrb;if(!o||typeof o!=='object'){o={};window.kairoOrb=o;}
if(typeof o.request!=='function'){o.request=request;}if(typeof o.onUpdate!=='function'){o.onUpdate=onUpdate;}return o;}
function request(action,params){parent.postMessage({source:'kairo-orb',type:'action',action:action,params:params||{}},'*');}
function onUpdate(fn){handlers.push(fn);try{fn(last);}catch(e){}}
api();
window.addEventListener('message',function(e){var d=e.data;
if(e.source!==parent||!d||d.source!=='kairo-host'||d.type!=='update')return;last=d;var o=api();
if(typeof o.update==='function'){try{o.update(d.state,d.level,d);}catch(err){console.error(err);}}
for(var i=0;i<handlers.length;i++){try{handlers[i](d);}catch(err){console.error(err);}}
window.dispatchEvent(new CustomEvent('kairo-orb',{detail:d}));});
window.addEventListener('load',function(){api();parent.postMessage({source:'kairo-orb',type:'ready'},'*');});
})();</script>`;

/** The owner's HTML with the bridge injected first, ready for ``srcdoc``. */
export function buildSrcdoc(html: string): string {
  const headOpen = html.match(/<head[^>]*>/i);
  if (headOpen && headOpen.index !== undefined) {
    const at = headOpen.index + headOpen[0].length;
    return html.slice(0, at) + BRIDGE_SCRIPT + html.slice(at);
  }
  return BRIDGE_SCRIPT + html;
}

/** Validate a message from the iframe; returns the requested action or null. */
export function parseOrbMessage(data: unknown): OrbHtmlAction | 'ready' | null {
  if (!data || typeof data !== 'object') return null;
  const d = data as Record<string, unknown>;
  if (d.source !== 'kairo-orb') return null;
  if (d.type === 'ready') return 'ready';
  if (d.type === 'action' && typeof d.action === 'string' && (ORB_ACTIONS as readonly string[]).includes(d.action)) {
    return d.action as OrbHtmlAction;
  }
  return null;
}

export function updateMessage(state: OrbState, level: number, connected: boolean): OrbUpdate {
  return { source: 'kairo-host', type: 'update', state, level: Math.round(level * 1000) / 1000, connected };
}
