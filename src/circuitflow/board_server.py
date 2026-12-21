"""The board, served by the plant itself (stdlib HTTP, no dependencies).

When a factory runs outside Circuitry there is no host board — so `serve()`
serves one: a direct port of the Circuitry factory board (InboxEditor),
server-rendered by this process over the same board data. Same columns in
the same order (Specs, Issues, Jira, custom lists incl. Backlog, Triage,
Queued, In Progress, Review, Approved, Shipped), same zinc styling
and tints (dark by default; light via the header theme toggle), same
header gestures (New ticket composer, Run/Stop, + List,
the Board/List display-mode switch, the gear that slides the config panel
in from the right, search), drag a
card between lanes (or move it from the card menu's Move submenu — other
lanes only, landing with the target lane scrolled into view; on a phone
the preview and config panels take the whole screen; on touch, long-press
a card to lift it, then drag — a mouse drags immediately), drag a column header to rearrange lanes, collapse a
lane to its shelf strip (tap a lane to select it, tap it again to toggle
its expansion), rename lanes, and the FactoryConfigPanel fields
persisted to the project's `.circuitflow/config.json` for the plant to read.

If a password is set the whole board sits behind a login (one shared
password, a session cookie); the caller decides whether that is wanted.
"""

from __future__ import annotations

import html
import hmac
import json
import secrets
import threading
import time
import uuid
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlparse

from .debuglog import get_logger
from .fleet import (ACTION_SCOPES, DEFAULT_SCOPES, QUEUE_SCOPE, FleetError,
                    RemoteFactory, apply_fleet_action, clear_fleet_credential,
                    file_remote_ticket, fleet_info, load_fleet_credential,
                    normalise_fleet_config, normalise_relationships,
                    review_lane_name, save_fleet_credential)
from .websearch import recent_failures

_log = get_logger("board")


# Derived lanes mirror Circuitry's LANES: In Progress / Review / Approved
# (state "done"), renamable via config laneNames.
_DERIVED = (
    ("in-flight", "In Progress", "#90AAE4", "factory"),
    ("review", "Review", "#E5A880", "human"),
    ("done", "Approved", "#98BE84", None),
)
_PROVIDERS = (("github", "Issues"), ("jira", "Jira"))

_CSS = """
*{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:#3f3f46 #18181b}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-track{background:#18181b}
::-webkit-scrollbar-thumb{background:#3f3f46;border-radius:6px;border:2px solid #18181b}
::-webkit-scrollbar-thumb:hover{background:#52525b}
html,body{height:100%}
body{font-family:system-ui,sans-serif;margin:0;color:#d4d4d8;background:#111113;font-size:12px}
a{color:#90AAE4;text-decoration:none}
@keyframes spin{to{transform:rotate(360deg)}}
.spinner{display:inline-block;width:12px;height:12px;border:2px solid rgba(144,170,228,.3);border-top-color:#90AAE4;border-radius:50%;animation:spin .8s linear infinite;flex:none;margin-top:1px}
header{display:flex;align-items:center;gap:.5rem;padding:.5rem .75rem;border-bottom:1px solid rgba(63,63,70,.6);flex-wrap:wrap}
.btn-blue{background:#90AAE4;color:#1C1C1E;border:0;border-radius:6px;padding:.45rem .7rem;font-size:12px;font-weight:500;cursor:pointer}
.btn-blue:hover{background:#A5BCEC}
.btn{background:#27272a;color:#d4d4d8;border:1px solid rgba(63,63,70,.6);border-radius:4px;padding:.3rem .6rem;font-size:11px;cursor:pointer}
.btn:hover{background:#3f3f46}
.btn-stop{background:rgba(220,38,38,.9);color:#fff;border:0}
.btn-run{background:rgba(16,185,129,.15);color:#34d399;border:1px solid rgba(5,150,105,.3)}
.iconbtn{margin-left:auto;background:none;border:0;color:#71717a;padding:.25rem;border-radius:4px;cursor:pointer;display:inline-flex}
.iconbtn:hover{color:#d4d4d8} .iconbtn.on{background:rgba(63,63,70,.7);color:#f4f4f5}
.iconbtn+.iconbtn{margin-left:0}
#searchbar{display:none;align-items:center;gap:.5rem;padding:.5rem .75rem;border-bottom:1px solid rgba(63,63,70,.6)}
#searchbar.open{display:flex}
#composer{display:none;align-items:center;gap:.5rem;flex:1;min-width:280px;flex-wrap:wrap}
#composer.open{display:flex}
#composer textarea{flex:1;min-width:180px;background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.7);border-radius:6px;color:#e4e4e7;padding:.45rem .6rem;font-size:12px;outline:none;resize:none;overflow:hidden;line-height:1.55;font-family:inherit}
#composer textarea:focus{border-color:rgba(144,170,228,.7)}
main{display:flex;height:calc(100vh - 45px);min-height:0}
.brand{display:flex;align-items:center;gap:6px;margin-right:.5rem;flex:none}
.brand img{border-radius:4px}
.wordmark{font-weight:700;font-size:18px;line-height:28px;white-space:nowrap;
background:linear-gradient(90deg,#06b6d4,#c084fc);-webkit-background-clip:text;background-clip:text;color:transparent}
#board{display:flex;overflow-x:auto;flex:1;min-width:0;padding:.5rem;align-items:flex-start}
.col{position:relative;width:224px;flex:0 0 224px;height:auto;display:flex;flex-direction:column;background:rgba(24,24,27,.4);border:1px solid rgba(63,63,70,.6);border-radius:8px;overflow:visible;max-height:calc(100% - 2.75rem);margin-bottom:2.75rem}
.col>h2{border-radius:8px 8px 0 0}
.lane-addwrap{position:absolute;left:0;right:0;top:calc(100% + 4px);padding:0;z-index:3}
.lane-add{width:100%;background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.6);border-radius:6px;color:#a1a1aa;font-size:14px;line-height:1.4;cursor:pointer;opacity:0;transition:opacity .15s}
.col:hover .lane-add{opacity:1}
.col[data-state='specs'] .lane-add{opacity:1}
.lane-add:hover{color:#e4e4e7;background:#27272a}
.lane-composer{border-color:#4b8bf5;background:#1c1c1f}
.lane-composer textarea{width:100%;background:none;border:0;color:#f4f4f5;font-size:13px;outline:none;resize:none;font-family:inherit;min-height:44px}
.lane-composer textarea::placeholder{color:#71717a}
.lc-bar{display:flex;align-items:center;justify-content:space-between;margin-top:.35rem}
.lc-kind{background:#27272a;border:1px solid #3f3f46;border-radius:6px;color:#d4d4d8;font-size:11px;padding:.25rem .4rem;outline:none}
.lc-go{background:#27272a;border:1px solid #3f3f46;border-radius:6px;color:#d4d4d8;padding:.3rem .55rem;cursor:pointer;font-size:12px}
.lc-go:hover{background:#3f3f46;color:#fff}
.col.owner-factory{border-color:rgba(144,170,228,.3)} .col.owner-human{border-color:rgba(229,168,128,.3)}
.col.drop{border-color:#90AAE4;background:rgba(144,170,228,.08)}
.col>h2{font-size:12px;margin:0;padding:.5rem .75rem;border-bottom:1px solid rgba(63,63,70,.6);font-weight:600;display:flex;gap:.35rem;align-items:center;cursor:grab;color:#d4d4d8;flex:none}
.col>h2:active{cursor:grabbing} .col.target>h2{color:#f4f4f5}
.col>h2 .lane-name{font-weight:600} .col.target>h2 .lane-name{color:#f4f4f5!important}
.col>h2 .lane-extra{color:#71717a;font-weight:400;font-size:12px;display:inline-flex;gap:.3rem;align-items:center}
.col>h2 svg{flex:none}
.col.owner-factory>h2{background:rgba(144,170,228,.05)} .col.owner-human>h2{background:rgba(229,168,128,.05)}
.col .count{margin-left:auto;font-size:10px;color:#71717a;font-weight:400}
.col .collapse-btn{background:none;border:0;color:#71717a;cursor:pointer;padding:0 .15rem;font-size:15px;line-height:1}
.col .collapse-btn:hover{color:#d4d4d8}
.resize{position:absolute;right:-3px;top:0;bottom:0;width:6px;cursor:col-resize;z-index:2}
.resize:hover{background:rgba(144,170,228,.4)}
.cards{position:relative;padding:.375rem;display:flex;flex-direction:column;gap:.375rem;overflow-y:auto;flex:1;min-height:0}
.card{background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.7);border-radius:6px;padding:.5rem;cursor:grab;font-size:12px;color:#e4e4e7}
.card[data-id]{touch-action:none}
.card:active{cursor:grabbing} .card:hover{border-color:#52525b}
.card{user-select:none;-webkit-user-select:none}
.ttl-link{cursor:pointer}
.card.selected{border-color:rgba(144,170,228,.7);background:rgba(144,170,228,.1)}
.insert-line{position:absolute;left:6px;right:6px;height:2px;border-radius:999px;background:#90AAE4;box-shadow:0 0 6px rgba(144,170,228,.8);pointer-events:none}
.ctxmenu{position:fixed;z-index:9999;min-width:176px;padding:4px 0;border-radius:6px;border:1px solid #3f3f46;background:#18181b;box-shadow:0 8px 24px rgba(0,0,0,.5);font-size:12px}
.ctx-item{display:flex;align-items:center;gap:.4rem;width:100%;text-align:left;background:none;border:0;color:#d4d4d8;padding:4px 12px;cursor:pointer;font-size:12px}
.ctx-item:hover{background:#27272a}
.ctx-head{padding:6px 12px 2px;font-size:10px;color:#71717a}
.ctx-sep{border-top:1px solid #3f3f46;margin:4px 0}
.ai-badge{margin-left:auto;font-size:9px;font-weight:600;line-height:1;padding:2px 4px;border-radius:3px;color:#98BE84;background:rgba(152,190,132,.2)}
.card.splitting{opacity:.55;cursor:wait}
.split-error{background:rgba(220,38,38,.15);color:#FCA5A5;border-bottom:1px solid rgba(220,38,38,.4);padding:.5rem .75rem;font-size:12px}
.search-error{background:rgba(245,158,11,.12);color:#FCD34D;border-bottom:1px solid rgba(245,158,11,.35);padding:.5rem .75rem;font-size:12px}
.card .topline{display:flex;align-items:flex-start;justify-content:space-between;gap:.25rem}
.card .ttl{color:#e4e4e7;line-height:1.35;display:flex;gap:.35rem;align-items:flex-start}
.card .prio{font-size:10px;flex:none} .card .rcount{font-size:10px;color:#71717a;flex:none}
.row2{display:flex;align-items:center;gap:.5rem;margin-top:.25rem;font-size:10px;color:#71717a;min-height:14px}
.row2 .wait{color:#E5A880} .row2 .feat{color:#a1a1aa}
.chip{font-size:10px;padding:.05rem .3rem;border-radius:4px;background:rgba(82,82,91,.6);color:#d4d4d8}
.chip.spec{background:rgba(152,190,132,.2);color:#98BE84}
.chip.lands{background:rgba(144,170,228,.18);color:#90AAE4}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;flex:none}
.reviews{display:flex;gap:.375rem;margin-top:.4rem}
.reviews button{font-size:10px;padding:.15rem .4rem;border:0;border-radius:4px;cursor:pointer;font-weight:500}
.approve{background:rgba(152,190,132,.2);color:#98BE84} .approve:hover{background:rgba(152,190,132,.3)}
.reject{background:rgba(229,168,128,.15);color:#E5A880} .reject:hover{background:rgba(229,168,128,.25)}
.shelf{align-self:stretch;width:28px;flex:0 0 28px;background:rgba(39,39,42,.4);border:1px solid rgba(63,63,70,.6);border-radius:6px;cursor:pointer;display:flex;flex-direction:column;align-items:center;padding:.5rem 0;gap:.5rem;color:#a1a1aa}
.shelf:hover{background:rgba(39,39,42,.7)}
.shelf .vname{writing-mode:vertical-rl;transform:rotate(180deg);font-size:11px;font-weight:600;white-space:nowrap}
.shelf .cnt{font-size:10px;color:#71717a} .shelf .attn{width:6px;height:6px;border-radius:50%;background:#FDE89A}
.shelf.drop{border-color:#90AAE4;background:rgba(144,170,228,.15)}
footer.sync{display:flex;align-items:center;gap:.4rem;padding:.4rem .6rem;border-top:1px solid rgba(63,63,70,.6);font-size:10px;color:#71717a;flex:none}
#preview{width:380px;flex:0 0 380px;border-left:1px solid rgba(63,63,70,.6);background:#18181b;overflow-y:auto;padding:.75rem;font-size:12px}
#preview h1{font-size:13px} #preview table{border-collapse:collapse;width:100%}
#preview td,#preview th{border:1px solid #27272a;padding:.3rem .5rem;text-align:left;vertical-align:top}
#preview .tabs{display:flex;gap:.3rem;margin:.6rem 0}
#preview .tabs button{background:none;border:0;color:#a1a1aa;cursor:pointer;font-size:11px;padding:.25rem .5rem;border-radius:4px}
#preview .tabs button.on{background:rgba(63,63,70,.7);color:#f4f4f5}
#configPanel{position:fixed;top:0;right:0;bottom:0;width:288px;background:#18181b;border-left:1px solid #27272a;box-shadow:-8px 0 24px rgba(0,0,0,.5);transform:translateX(100%);transition:transform .3s;z-index:40;display:flex;flex-direction:column;font-size:12px;color:#d4d4d8}
#configPanel.open{transform:translateX(0)}
#configPanel .chead{display:flex;align-items:center;padding:.5rem .75rem;border-bottom:1px solid #27272a;flex:none}
#configPanel .chead b{font-size:11px;font-weight:500;color:#e4e4e7}
#configPanel .cbody{overflow-y:auto;padding:.75rem;display:flex;flex-direction:column;gap:1rem}
#configPanel h2{font-size:10px;text-transform:uppercase;letter-spacing:.05em;color:#71717a;margin:0 0 .35rem}
#configPanel input[type=text],#configPanel input[type=number],#configPanel select,#configPanel textarea{width:100%;padding:.25rem .5rem;background:#27272a;border:1px solid #3f3f46;border-radius:4px;color:#f4f4f5;font-size:12px}
#configPanel input:focus,#configPanel select:focus{border-color:#3b82f6;outline:none}
#configPanel textarea{min-height:4rem}
#configPanel .check{display:flex;gap:.5rem;align-items:center;cursor:pointer}
#configPanel .hint{color:#52525b;font-size:10px}
#tokenFooter{position:fixed;right:0;bottom:0;z-index:30;padding:2px 8px;font-size:10px;line-height:1.4;color:#71717a;background:rgba(24,24,27,.85);border-top:1px solid #27272a;border-left:1px solid #27272a;border-top-left-radius:6px;pointer-events:none}
.badge{background:rgba(253,232,154,.15);color:#FDE89A;font-size:10px;padding:.1rem .45rem;border-radius:999px}
.empty{color:#52525b;font-size:10px;padding:.75rem .25rem;text-align:center}
.hidden-card{display:none!important}
#preview{display:flex;flex-direction:column}
.pv-head{display:flex;align-items:center;gap:.25rem;padding:.5rem .75rem;border-bottom:1px solid rgba(63,63,70,.6);flex:none}
.pv-tab{font-size:12px;padding:.25rem .5rem;border-radius:6px;color:#a1a1aa;display:inline-flex;gap:.35rem;align-items:center;text-decoration:none}
.pv-tab:hover{color:#e4e4e7;background:rgba(39,39,42,.6)}
.pv-tab.on{background:rgba(144,170,228,.15);color:#90AAE4;font-weight:500}
.pv-count{font-size:10px;padding:0 .3rem;border-radius:4px;background:rgba(253,232,154,.15);color:#FDE89A}
.pv-tcount{font-size:10px;padding:0 .3rem;border-radius:4px;background:rgba(82,82,91,.6);color:#d4d4d8}
.pv-icon{color:#71717a;padding:.25rem;border-radius:4px;text-decoration:none;display:inline-flex;background:none;border:0;cursor:pointer;font-size:13px}
.pv-icon:hover{color:#d4d4d8} .pv-icon.on{background:rgba(63,63,70,.7);color:#f4f4f5}
.pv-body{overflow-y:auto;padding:.75rem;display:flex;flex-direction:column;gap:.75rem;flex:1}
.pv-body-col{overflow-y:auto;padding:.75rem;display:flex;flex-direction:column;gap:.5rem;flex:1}
.pv-titlerow{display:flex;gap:.5rem;align-items:center;flex:none}
.pv-titlerow input{flex:1;min-width:0;background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.7);border-radius:6px;color:#f4f4f5;padding:.45rem .6rem;font-size:13px;font-weight:500;outline:none}
.pv-titlerow input:focus{border-color:rgba(144,170,228,.7)}
.pv-glyph{padding:.4rem .5rem;border-radius:6px;border:1px solid rgba(63,63,70,.7);background:rgba(39,39,42,.6);flex:none}
.pv-selectrow{display:flex;gap:.5rem;flex:none}
.pv-selectrow select{background:#27272a;border:1px solid #3f3f46;border-radius:4px;color:#d4d4d8;padding:.3rem .4rem;font-size:11px;outline:none}
.pv-noteshead{display:flex;justify-content:space-between;align-items:center;flex:none}
.pv-noteshead span{font-size:10px;font-weight:600;color:#a1a1aa}
.pv-noteshead button{background:none;border:0;color:#90AAE4;font-size:10px;cursor:pointer}
.pv-notesview{width:100%;min-height:7rem;overflow:auto;border:1px solid rgba(63,63,70,.7);background:rgba(39,39,42,.6);border-radius:6px;padding:.5rem}
.pv-notesec{margin-bottom:.6rem} .pv-notesec-label{font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:#90AAE4;margin-bottom:.2rem}
.pv-noteline{font-size:12px;color:#d4d4d8;display:flex;gap:.35rem} .pv-bullet{color:#90AAE4}
#notesEdit textarea{width:100%;min-height:7rem;background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.7);border-radius:6px;color:#e4e4e7;padding:.5rem;font-size:12px;outline:none;resize:vertical}
.pv-box{border:1px solid rgba(63,63,70,.6);background:rgba(39,39,42,.4);border-radius:6px;padding:.5rem;flex:none}
.pv-boxhead{font-size:10px;font-weight:600;color:#a1a1aa;display:flex;gap:.35rem;align-items:center;margin-bottom:.35rem}
.pv-deprow{display:flex;gap:.4rem;align-items:center;font-size:11px;padding:.15rem 0}
.pv-deptitle{color:#d4d4d8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pv-row{border:1px solid rgba(63,63,70,.6);background:rgba(39,39,42,.4);border-radius:6px;padding:.5rem}
.pv-rowhead{display:flex;gap:.4rem;align-items:center;font-size:10px;margin-bottom:.35rem}
.pv-badge{font-weight:600;padding:.1rem .4rem;border-radius:3px;color:#fff}
.pv-when{color:#52525b;margin-left:auto}
.pv-text{font-size:12px;color:#d4d4d8;white-space:pre-wrap}
.pv-more{color:#90AAE4;font-size:10px;text-decoration:underline;cursor:pointer;margin-top:.3rem}
.pv-comment{display:flex;gap:.4rem;margin-top:auto;padding-top:.6rem}
.pv-comment input{flex:1;min-width:0;background:rgba(39,39,42,.6);border:1px solid rgba(63,63,70,.6);border-radius:6px;color:#e4e4e7;padding:.4rem .6rem;font-size:12px;outline:none}
.pv-empty{font-size:12px;color:#71717a;font-style:italic;text-align:center;padding:.75rem 0}
.pv-logrow{font-size:11px;color:#a1a1aa;padding:.25rem 0;border-bottom:1px solid #27272a}
main.below{flex-direction:column} main.below #preview{width:auto;height:42%;flex:none;border-left:0;border-top:1px solid rgba(63,63,70,.6)}
@media (max-width:600px){
  /* PHONE (owner, 2026-12-13): the preview and the config slide-out take the
     WHOLE screen — a 380px side panel or a 42% strip below the board cannot
     work at phone width. The preview only renders with a ticket open, so
     full-view never covers the board uninvited; its ✕ (finger-sized here)
     is the way back. Menu rows grow to touch size too. */
  #preview{position:fixed;inset:0;width:auto;flex:none;z-index:60;border-left:0}
  main.below #preview{height:auto}
  #preview .pv-icon{padding:.55rem .65rem;font-size:15px}
  #configPanel{width:100%;left:0}
  .ctx-item{padding:9px 14px}
  #composer{min-width:0;flex-basis:100%}
}
/* display-mode switch (header): kanban lanes / file-tree list */
.mode-switch{display:inline-flex;border:1px solid rgba(63,63,70,.8);border-radius:6px;overflow:hidden;flex:none}
.mode-btn{background:#27272a;color:#a1a1aa;border:0;padding:.35rem .6rem;font-size:11px;cursor:pointer;display:inline-flex;gap:.3rem;align-items:center}
.mode-btn+#mode-list{border-left:1px solid rgba(63,63,70,.8)}
.mode-btn.on{background:#3f3f46;color:#f4f4f5}
/* LIST MODE: the board becomes a file tree — lanes are folders stacked
   vertically, tickets indented under their lane behind a guide line. The
   DOM is identical (section.col > h2 + .cards), so drag/drop, insertion
   lines, quick-add and collapse all keep working unchanged. */
#board.list-mode{flex-direction:column;overflow-x:hidden;overflow-y:auto;gap:.15rem;align-items:stretch;min-height:0}
#board.list-mode .col{width:auto;flex:none;max-height:none;margin-bottom:0;background:transparent;border:0;border-radius:0;box-shadow:none}
#board.list-mode .col>h2{background:transparent;border-bottom:0;border-radius:0;padding:.35rem .5rem}
#board.list-mode .col.owner-factory>h2,#board.list-mode .col.owner-human>h2{background:transparent}
#board.list-mode .col>h2 .count{background:transparent;color:#71717a;padding:0}
#board.list-mode .col>h2 .collapse-btn{font-size:15px;padding:.1rem .3rem}
#board.list-mode .col .cards{overflow-y:visible;margin:.05rem .5rem .3rem 1.55rem;border-left:0;padding:.05rem 0 .05rem .25rem;gap:.05rem}
#board.list-mode .card{position:relative;display:flex;align-items:center;gap:.65rem;border:0;background:transparent;border-radius:4px;padding:.3rem .5rem;box-shadow:none}
#board.list-mode .card:hover{background:rgba(255,255,255,.05)}
#board.list-mode .card::before{display:none}
#board.list-mode .card .topline{flex:1;min-width:0;align-items:center}
#board.list-mode .card .ttl{min-width:0;align-items:center}
#board.list-mode .card .ttl-link{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#board.list-mode .card .row2{margin-top:0;min-height:0;flex:none;align-items:center}
#board.list-mode .card .reviews{margin-top:0;flex:none;align-items:center}
#board.list-mode .empty{text-align:left;padding:.2rem .5rem}
#board.list-mode .lane-addwrap{position:static;margin:.05rem .65rem .4rem 1.8rem}
#board.list-mode .lane-add{width:auto;display:inline-flex;opacity:.7;border:0;background:transparent;padding:.15rem .45rem;font-size:13px;line-height:1.3}
#board.list-mode .lane-add:hover{opacity:1;background:rgba(255,255,255,.06)}
#board.list-mode .resize{display:none}
.col.collapsed-hdr>h2{border-bottom:0;border-radius:8px}
.shelf.target{border-color:#90AAE4;color:#f4f4f5}
.touch-ghost{position:fixed;z-index:9999;pointer-events:none;max-width:280px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:7px 12px;border-radius:8px;background:#27272a;border:1.5px solid #90AAE4;color:#f4f4f5;font:600 12px/1.2 system-ui,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.45)}
.card.drag-armed{outline:2px solid #90AAE4}
/* LIGHT THEME: html.light (the head script sets it from data-theme before
   first paint; the header toggle flips dark/light and persists boardTheme).
   Dark above is the default state. */
html.light{color-scheme:light}
html.light body{background:#f4f4f6;color:#27272a}
html.light *{scrollbar-color:#c1c5cb #f1f3f4}
html.light ::-webkit-scrollbar-track{background:#eceef0}
html.light ::-webkit-scrollbar-thumb{background:#c1c5cb;border-color:#eceef0}
html.light ::-webkit-scrollbar-thumb:hover{background:#a1a5ab}
html.light header{border-bottom-color:#d9dce0}
html.light .btn{background:#fff;color:#27272a;border-color:#d4d4d8}
html.light .btn:hover{background:#f4f4f5}
html.light .iconbtn{color:#71717a} html.light .iconbtn:hover{color:#27272a} html.light .iconbtn.on{background:#e4e4e7;color:#18181b}
html.light #composer textarea{background:#fff;border-color:#d4d4d8;color:#27272a}
html.light #searchbar input{background:#fff!important;color:#27272a!important;border-color:#d4d4d8!important}
html.light .mode-switch{border-color:#d4d4d8}
html.light .mode-btn{background:#fff;color:#71717a}
html.light .mode-btn+#mode-list{border-left-color:#d4d4d8}
html.light .mode-btn.on{background:#e4e4e7;color:#18181b}
html.light .col{background:#fff;border-color:#d4d4d8}
html.light .col>h2{color:#27272a;border-bottom-color:#e4e4e7}
html.light .col>h2 .lane-extra{color:#a1a1aa}
html.light .col .count{color:#a1a1aa}
html.light .col .collapse-btn{color:#a1a1aa} html.light .col .collapse-btn:hover{color:#27272a}
html.light #board.list-mode .col{background:transparent;border:0;box-shadow:none}
html.light #board.list-mode .col>h2{background:transparent;border-bottom:0}
html.light #board.list-mode .col.owner-factory>h2,html.light #board.list-mode .col.owner-human>h2{background:transparent}
html.light #board.list-mode .col>h2 .count{background:transparent;color:#a1a1aa}
html.light #board.list-mode .card{background:transparent;border:0;box-shadow:none}
html.light #board.list-mode .card:hover{background:rgba(0,0,0,.05)}
html.light #board.list-mode .lane-add{border:0;background:transparent;color:#71717a}
html.light #board.list-mode .lane-add:hover{background:rgba(0,0,0,.05)}
html.light .card{background:#fff;border-color:#d9dce0;color:#27272a}
html.light .card:hover{border-color:#a1a1aa}
html.light .card.selected{border-color:rgba(59,130,246,.7);background:rgba(144,170,228,.16)}
html.light .card .ttl{color:#27272a}
html.light .row2{color:#71717a}
html.light .chip{background:#e4e4e7;color:#3f3f46}
html.light .shelf{background:#fff;border-color:#d4d4d8;color:#71717a}
html.light .shelf:hover{background:#f4f4f5}
html.light .shelf .cnt{color:#a1a1aa}
html.light .empty{color:#a1a1aa}
html.light .lane-add{background:#fff;border-color:#d4d4d8;color:#71717a}
html.light .lane-add:hover{color:#27272a;background:#f4f4f5}
html.light .lane-composer{background:#fff;border-color:#4b8bf5}
html.light .lane-composer textarea{color:#27272a}
html.light .lc-kind{background:#f4f4f5;border-color:#d4d4d8;color:#27272a}
html.light .lc-go{background:#f4f4f5;border-color:#d4d4d8;color:#27272a}
html.light footer.sync{border-top-color:#e4e4e7;color:#a1a1aa}
html.light #preview{background:#fff;border-left-color:#d9dce0;color:#27272a}
html.light #preview td,html.light #preview th{border-color:#e4e4e7}
html.light .pv-tab{color:#52525b} html.light .pv-tab:hover{color:#18181b;background:#f4f4f5} html.light .pv-tab.on{background:rgba(144,170,228,.18);color:#2563eb}
html.light .pv-icon{color:#71717a} html.light .pv-icon:hover{color:#18181b} html.light .pv-icon.on{background:#e4e4e7;color:#18181b}
html.light .pv-titlerow input{background:#fff;border-color:#d4d4d8;color:#27272a}
html.light .pv-glyph{background:#fff;border-color:#d4d4d8}
html.light .pv-selectrow select{background:#fff;border-color:#d4d4d8;color:#27272a}
html.light .pv-notesview{background:#fff;border-color:#d9dce0;color:#27272a}
html.light .pv-notesec-label{color:#2563eb}
html.light .pv-noteline{color:#3f3f46} html.light .pv-bullet{color:#2563eb}
html.light #notesEdit textarea{background:#fff;border-color:#d4d4d8;color:#27272a}
html.light .pv-box,html.light .pv-row{background:#fafafa;border-color:#e4e4e7}
html.light .pv-boxhead{color:#52525b}
html.light .pv-deptitle{color:#27272a}
html.light .pv-text{color:#3f3f46}
html.light .pv-comment input{background:#fff;border-color:#d4d4d8;color:#27272a}
html.light .pv-logrow{border-bottom-color:#e4e4e7;color:#52525b}
html.light .pv-empty{color:#71717a}
html.light #configPanel{background:#fff;border-left-color:#e4e4e7;color:#27272a;box-shadow:-8px 0 24px rgba(0,0,0,.15)}
html.light #tokenFooter{color:#a1a1aa;background:rgba(255,255,255,.85);border-color:#e4e4e7}
html.light #configPanel .chead{border-bottom-color:#e4e4e7}
html.light #configPanel .chead b{color:#27272a}
html.light #configPanel h2{color:#a1a1aa}
html.light #configPanel input[type=text],html.light #configPanel input[type=number],html.light #configPanel select,html.light #configPanel textarea{background:#fff;border-color:#d4d4d8;color:#27272a}
html.light .ctxmenu{background:#fff;border-color:#d4d4d8;box-shadow:0 8px 24px rgba(0,0,0,.15)}
html.light .ctx-item{color:#27272a} html.light .ctx-item:hover{background:#f4f4f5}
html.light .ctx-head{color:#a1a1aa}
html.light .ctx-sep{border-top-color:#e4e4e7}
html.light .touch-ghost{background:#fff;color:#27272a;box-shadow:0 8px 24px rgba(0,0,0,.18)}
/* light-theme contrast: the lane tints are dark-theme pastels (#90AAE4 /
   #E5A880 / #98BE84) that wash out on white — deepen per lane (the inline
   style=color needs !important), and deepen the pale grays. */
html.light .lane-name{color:#3f3f46!important}
html.light .col[data-state='specs'] .lane-name{color:#8a5a33!important}
html.light .col[data-state='triage'] .lane-name{color:#2f6fd6!important}
html.light .col[data-state='queued'] .lane-name{color:#2f6fd6!important}
html.light .col[data-state='in-flight'] .lane-name{color:#2f6fd6!important}
html.light .col[data-state='review'] .lane-name{color:#b45f26!important}
html.light .col[data-state='done'] .lane-name{color:#4c7a38!important}
html.light .col[data-state='shipped'] .lane-name{color:#4c7a38!important}
html.light .shelf .vname{color:#52525b}
html.light .shelf .cnt{color:#71717a}
html.light .empty{color:#71717a}
html.light .col .count{color:#71717a}
html.light .col .collapse-btn{color:#8a8f98}
html.light .col>h2 .lane-extra{color:#8a8f98}
html.light .lane-add{color:#52525b;opacity:1}
html.light .row2 .wait{color:#b45f26}
html.light .chip.spec{color:#4c7a38;background:rgba(76,122,56,.14)}
html.light .prio{font-weight:700}
html.light .badge{color:#8a5a20;background:rgba(245,197,66,.25)}
html.light .search-error{color:#92400e}
html.light .split-error{color:#b91c1c}
/* In light theme the header may stay dark when the OS/browser chrome is
   dark (owner): the board goes light, the chrome bar keeps the dark zinc. */
@media (prefers-color-scheme: dark){
  html.light header{background:#18181b;border-bottom-color:rgba(63,63,70,.6)}
  html.light header .btn{background:#27272a;color:#d4d4d8;border-color:rgba(63,63,70,.6)}
  html.light header .btn:hover{background:#3f3f46}
  html.light header .iconbtn{color:#71717a}
  html.light header .iconbtn:hover{color:#d4d4d8}
  html.light header .iconbtn.on{background:rgba(63,63,70,.7);color:#f4f4f5}
  html.light header .mode-switch{border-color:rgba(63,63,70,.8)}
  html.light header .mode-btn{background:#27272a;color:#a1a1aa}
  html.light header .mode-btn+#mode-list{border-left-color:rgba(63,63,70,.8)}
  html.light header .mode-btn.on{background:#3f3f46;color:#f4f4f5}
  html.light header #composer textarea{background:rgba(39,39,42,.6);border-color:rgba(63,63,70,.7);color:#e4e4e7}
}
""".strip()

_JS = r"""
const prefs = (body)=>fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(()=>location.reload());
let dragInFlight=false; // native dragstart..dragend / touch arm..release: never reload mid-drag
const collapsedNow = new Set(COLLAPSED);
document.querySelectorAll('.collapse-btn').forEach(b=>b.addEventListener('click',e=>{
  e.stopPropagation();
  const k=b.dataset.key; collapsedNow.has(k)?collapsedNow.delete(k):collapsedNow.add(k);
  prefs({collapsed:[...collapsedNow]});
}));
// THE LANE TAP (Circuitry parity): tap an unselected lane to SELECT it
// (composer target, header lit); tap the selected lane again to toggle its
// expansion. A shelf strip for the selected lane therefore expands on tap;
// for any other lane the first tap only selects (painted live + persisted,
// no reload — the strip stays a strip until the second tap).
document.querySelectorAll('.shelf').forEach(s=>s.addEventListener('click',()=>{
  const k=s.dataset.state;
  if(s.classList.contains('target')){collapsedNow.delete(k);prefs({collapsed:[...collapsedNow]});return;}
  setTargetColumn(s);}));
// rename by double-click (derived lanes + lists)
document.querySelectorAll('h2[data-rename]').forEach(h=>h.addEventListener('dblclick',e=>{
  e.stopPropagation();
  const name=prompt('Rename lane',h.dataset.current||''); if(name===null) return;
  fetch('/api/rename',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({kind:h.dataset.rename,key:h.dataset.key,name:name})}).then(()=>location.reload());
}));
// composer + column targeting
let targetCol='queued', targetLabel='Queued';
const composer=document.getElementById('composer');
document.getElementById('newticket').addEventListener('click',()=>{
  composer.classList.add('open'); document.getElementById('newticket').style.display='none';
  document.getElementById('ctitle').focus();
});
let expanded=false, boxGrew=false, titleEnters=0;
const ctitle=document.getElementById('ctitle');
const ftitle=document.getElementById('ftitle'), fnotes=document.getElementById('fnotes');
function expandForm(title,notes,focus){
  expanded=true; ctitle.style.display='none';
  const f2=document.getElementById('cform2'); f2.style.display='flex';
  document.getElementById('cback').style.display='';
  ftitle.value=title; fnotes.value=notes; titleEnters=0;
  (focus==='notes'?fnotes:ftitle).focus();}
function collapseToSingle(text){
  expanded=false; document.getElementById('cform2').style.display='none';
  document.getElementById('cback').style.display='none';
  ctitle.style.display=''; ctitle.value=text; ctitle.style.height='auto'; ctitle.focus();}
function closeComposer(){
  expanded=false;
  document.getElementById('cform2').style.display='none';
  document.getElementById('cback').style.display='none';
  composer.classList.remove('open'); document.getElementById('newticket').style.display='';
  ctitle.style.display=''; ctitle.value=''; ctitle.style.height='auto';
  ftitle.value=''; fnotes.value=''; boxGrew=false;}
document.getElementById('ccancel').addEventListener('click',closeComposer);
document.getElementById('cback').addEventListener('click',()=>collapseToSingle(fnotes.value||ftitle.value));
function commitText(raw){
  const trimmed=raw.trim(); if(!trimmed) return;
  const lines=trimmed.split('\n').map(l=>l.trim()).filter(Boolean);
  const long=trimmed.length>=160||lines.some(l=>l.length>=100)||boxGrew; boxGrew=false;
  if(long){expandForm('',trimmed,'title');return;}
  if(lines.length>1){
    let chain=Promise.resolve();
    lines.forEach(line=>{chain=chain.then(()=>fetch('/tickets',{method:'POST',
      body:new URLSearchParams({title:line,target:targetCol,icon:document.getElementById('cicon').value})}))});
    chain.then(()=>location.reload()); closeComposer(); return;}
  expandForm(trimmed,'','notes');}
document.getElementById('composer').addEventListener('submit',e=>{
  e.preventDefault();
  document.getElementById('ctarget').value=targetCol;
  if(expanded){
    if(!fnotes.value.trim()&&!ftitle.value.trim()){closeComposer();return;}
    ctitle.value=ftitle.value; document.getElementById('cnotesval').value=fnotes.value;
    e.target.submit();
  } else {
    commitText(ctitle.value);
  }});
ctitle.addEventListener('input',()=>{
  ctitle.style.height='auto'; boxGrew=ctitle.scrollHeight>40;
  ctitle.style.height=Math.min(ctitle.scrollHeight,160)+'px';});
ctitle.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.preventDefault();closeComposer();}
  if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();commitText(ctitle.value);}});
ctitle.addEventListener('paste',e=>{
  const text=(e.clipboardData||window.clipboardData).getData('text');
  if(text.includes('\n')||text.length>=100){
    e.preventDefault(); commitText(text);}});
ftitle.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.preventDefault();collapseToSingle(fnotes.value||ftitle.value);}
  if(e.key==='Enter'){
    e.preventDefault(); titleEnters++;
    if(titleEnters>=2){document.getElementById('composer').requestSubmit();}
    else fnotes.focus();}});
fnotes.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.preventDefault();collapseToSingle(fnotes.value||ftitle.value);}
  if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();document.getElementById('composer').requestSubmit();}});
const GLYPHS=['✎','▦','🚀','◎','📥','🐙'];
let glyphIdx=0;
document.getElementById('iconpick').addEventListener('click',()=>{
  glyphIdx=(glyphIdx+1)%GLYPHS.length;
  document.getElementById('iconpick').textContent=GLYPHS[glyphIdx];
  document.getElementById('cicon').value=GLYPHS[glyphIdx];});
function applyTarget(col){
  document.querySelectorAll('.col,.shelf').forEach(c=>c.classList.remove('target'));
  col.classList.add('target'); targetCol=col.dataset.state;
  const h=col.querySelector('h2'); const vn=col.querySelector('.vname');
  targetLabel=(h&&h.dataset.label)||(vn&&vn.textContent)||targetCol;
  const p=document.getElementById('cwhere'); if(p) p.textContent=targetLabel;
  const ct=document.getElementById('ctitle');
  if(ct) ct.placeholder=`What needs doing? ⏎ short = title · long = description (name it after) · ${targetLabel} · Esc closes`;}
function setTargetColumn(col){
  applyTarget(col);
  fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({target:targetCol})});}
document.querySelectorAll('.col').forEach(col=>col.addEventListener('click',e=>{
  if(e.target.closest('.card')||e.target.closest('.collapse-btn')||e.target.closest('.resize')) return;
  // Tap on the SELECTED lane's header toggles its expansion; any other tap
  // on the lane (header included) selects it. Chebyshev button stays the
  // explicit immediate toggle. This is the col-header half of the lane tap
  // (the shelf-strip half is above); in list mode a collapsed lane is a
  // header-only .col.collapsed-hdr, so the same path expands it on tap 2.
  if(e.target.closest('h2')&&col.classList.contains('target')){
    const k=col.dataset.state;
    collapsedNow.has(k)?collapsedNow.delete(k):collapsedNow.add(k);
    prefs({collapsed:[...collapsedNow]}); return;}
  setTargetColumn(col);}));
const initialTarget=document.querySelector('.col.target,.shelf.target'); if(initialTarget) applyTarget(initialTarget);
// ── display mode + theme (header chrome) ────────────────────────────────
function setDisplayMode(m){
  fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({displayMode:m})}).then(()=>location.reload());}
document.getElementById('mode-kanban')?.addEventListener('click',()=>setDisplayMode('kanban'));
document.getElementById('mode-list')?.addEventListener('click',()=>setDisplayMode('list'));
// Phone layout (<=600px, the same cutoff as the phone CSS below) defaults
// to list until the user picks explicitly with the switch (persisted);
// any explicit pick wins on every device.
if(typeof DISPLAY_MODE_EXPLICIT!=='undefined'&&!DISPLAY_MODE_EXPLICIT&&window.matchMedia('(max-width: 600px)').matches){
  document.getElementById('board')?.classList.add('list-mode');
  const mk=document.getElementById('mode-kanban'),ml=document.getElementById('mode-list');
  if(mk){mk.classList.remove('on');mk.setAttribute('aria-pressed','false');}
  if(ml){ml.classList.add('on');ml.setAttribute('aria-pressed','true');}}
const themeBtn=document.getElementById('themebtn');
// Two states only: dark / light (persisted boardTheme). No auto. The icon is
// a subtle stroke glyph like the gear/search buttons, not an emoji.
const themeIconSun="<svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'><circle cx='12' cy='12' r='4'/><path d='M12 2v2'/><path d='M12 20v2'/><path d='m4.93 4.93 1.41 1.41'/><path d='m17.66 17.66 1.41 1.41'/><path d='M2 12h2'/><path d='M20 12h2'/><path d='m6.34 17.66-1.41 1.41'/><path d='m19.07 4.93-1.41 1.41'/></svg>";
const themeIconMoon="<svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'><path d='M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z'/></svg>";
function paintThemeBtn(){
  const t=document.documentElement.dataset.theme==='light'?'light':'dark';
  if(themeBtn){themeBtn.innerHTML=t==='light'?themeIconSun:themeIconMoon;themeBtn.title='Theme: '+t+' — click for '+(t==='light'?'dark':'light');}}
function applyTheme(){
  const light=document.documentElement.dataset.theme==='light';
  document.documentElement.classList.toggle('light',light);
  document.documentElement.style.colorScheme=light?'light':'dark';
  paintThemeBtn();}
themeBtn?.addEventListener('click',()=>{
  const nxt=document.documentElement.dataset.theme==='light'?'dark':'light';
  document.documentElement.dataset.theme=nxt;applyTheme();
  fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({theme:nxt})});});
applyTheme();
// Bottom-of-lane + (Jira-style): an inline title input opens in the lane;
// Enter creates the ticket there, Esc cancels.
document.querySelectorAll('.lane-add').forEach(b=>b.addEventListener('click',e=>{
  e.stopPropagation();
  const col=b.closest('.col'); if(!col||col.querySelector('.lane-composer')) return;
  applyTarget(col);
  const wrap=document.createElement('div'); wrap.className='card lane-composer';
  const isSpecLane=col.dataset.state==='specs';
  wrap.innerHTML="<input class='lc-title' placeholder='Name this ticket…' aria-label='Ticket title' style='display:none;width:100%;background:none;border:0;color:#f4f4f5;font-size:13px;font-weight:500;outline:none;margin-bottom:.35rem'>"
    +"<textarea rows='2' placeholder='What needs to be done?' aria-label='Ticket title'></textarea>"
    +"<div class='lc-bar'><select class='lc-kind' aria-label='Ticket type'>"
    +"<option value='ticket'"+(isSpecLane?'':' selected')+">☑ Task</option>"
    +"<option value='spec'"+(isSpecLane?' selected':'')+">▦ Spec</option></select>"
    +"<select class='lc-lands' aria-label='Lands as (specs)' title='Lands as — Shared: ships with the plant. Branch: own branch. Experimental: spike, never merges until promoted.'>"
    +"<option value='shared' selected>Shared</option><option value='branch'>Branch</option><option value='experimental'>Experimental</option></select>"
    +"<button type='button' class='lc-go' title='Create (Enter)'>↵</button></div>";
  col.querySelector('.cards').appendChild(wrap);
  const input=wrap.querySelector('textarea'); input.focus();
  const titleInput=wrap.querySelector('.lc-title');
  let expanded=false, boxGrew=false, titleEnters=0, committed=false, cancelled=false;
  const create=(title,notes)=>{
    committed=true;
    fetch('/tickets',{method:'POST',body:new URLSearchParams({title:title,notes:notes,target:col.dataset.state,
      kind:wrap.querySelector('.lc-kind').value,lands_as:wrap.querySelector('.lc-lands').value,icon:document.getElementById('cicon').value})})
      .then(()=>location.reload());};
  // Two-step resolution, as Circuitry's composer: short text keeps the title
  // and offers a description; long text keeps the description and offers a title.
  const resolveStep=()=>{
    const raw=input.value.trim(); if(!raw) return;
    const lines=raw.split('\n').map(l=>l.trim()).filter(Boolean);
    const long=raw.length>=160||lines.some(l=>l.length>=100)||boxGrew; boxGrew=false;
    if(long){expandInline('',raw,true);return;}
    if(lines.length>1){
      committed=true;
      let chain=Promise.resolve();
      lines.forEach(line=>{chain=chain.then(()=>fetch('/tickets',{method:'POST',
        body:new URLSearchParams({title:line,target:col.dataset.state,kind:wrap.querySelector('.lc-kind').value,icon:document.getElementById('cicon').value})}))});
      chain.then(()=>location.reload()); return;}
    expandInline(raw,'',false);};
  function expandInline(title,notes,focusTitle){
    expanded=true; titleInput.style.display=''; titleInput.value=title; input.value=notes; titleEnters=0;
    (focusTitle?titleInput:input).focus();}
  const submitExpanded=()=>{
    if(!input.value.trim()&&!titleInput.value.trim()){wrap.remove();return;}
    create(titleInput.value.trim(),input.value.trim());};
  titleInput.addEventListener('keydown',ev=>{
    if(ev.key==='Escape'){ev.preventDefault();expanded=false;titleInput.style.display='none';input.value=input.value||titleInput.value;input.focus();return;}
    if(ev.key==='Enter'){ev.preventDefault();titleEnters++;
      if(titleEnters>=2) submitExpanded(); else input.focus();}});
  input.addEventListener('input',()=>{boxGrew=input.scrollHeight>44;});
  input.addEventListener('keydown',ev=>{
    if(ev.key==='Escape'){cancelled=true;wrap.remove();return;}
    if(ev.key==='Enter'&&!ev.shiftKey){
      ev.preventDefault(); expanded?submitExpanded():resolveStep();}});
  wrap.querySelector('.lc-go').addEventListener('click',()=>{expanded?submitExpanded():resolveStep();});
  // Clicking away commits what was typed (the title just written becomes
  // the ticket) instead of discarding it on the next idle reload.
  const commitBlur=()=>{
    if(committed||cancelled)return;
    if(expanded){submitExpanded();return;}
    const raw=input.value.trim(); if(!raw){wrap.remove();return;}
    const lines=raw.split('\n').map(l=>l.trim()).filter(Boolean);
    const long=raw.length>=160||lines.some(l=>l.length>=100)||boxGrew; boxGrew=false;
    if(!long&&lines.length>1){
      committed=true;
      let chain=Promise.resolve();
      lines.forEach(line=>{chain=chain.then(()=>fetch('/tickets',{method:'POST',
        body:new URLSearchParams({title:line,target:col.dataset.state,kind:wrap.querySelector('.lc-kind').value,icon:document.getElementById('cicon').value})}))});
      chain.then(()=>location.reload());return;}
    create(raw,'');};
  wrap.addEventListener('focusout',ev=>{
    if(wrap.contains(ev.relatedTarget))return;
    commitBlur();});}));
// search
const searchbar=document.getElementById('searchbar');
document.getElementById('searchbtn').addEventListener('click',()=>{
  searchbar.classList.toggle('open'); searchbar.classList.contains('open')&&document.getElementById('q').focus();});
document.addEventListener('keydown',e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='f'){e.preventDefault();searchbar.classList.add('open');document.getElementById('q').focus();}
  if(e.key==='Escape'){document.getElementById('configPanel').classList.remove('open');searchbar.classList.remove('open');}});
document.getElementById('q').addEventListener('input',e=>{
  const q=e.target.value.toLowerCase();
  document.querySelectorAll('.card').forEach(c=>c.classList.toggle('hidden-card',!!q&&!c.textContent.toLowerCase().includes(q)));});
// config slide-out
const panel=document.getElementById('configPanel');
document.getElementById('gearbtn').addEventListener('click',()=>{
  panel.classList.toggle('open'); document.getElementById('gearbtn').classList.toggle('on',panel.classList.contains('open'));});
document.getElementById('configclose').addEventListener('click',()=>{panel.classList.remove('open');document.getElementById('gearbtn').classList.remove('on');});
if(new URLSearchParams(location.search).get('config')){
  panel.classList.add('open');document.getElementById('gearbtn').classList.add('on');
  const u=new URL(location); u.searchParams.delete('config'); u.searchParams.delete('saved');
  history.replaceState({},'',u.pathname+u.search);}
// idle poll: refresh the board only when the human is not typing/composing
setInterval(()=>{
  const ae=document.activeElement;
  const typing=ae&&['INPUT','TEXTAREA','SELECT'].includes(ae.tagName);
  const comp=document.getElementById('composer')&&document.getElementById('composer').classList.contains('open');
  const panelOpen=document.getElementById('configPanel')&&document.getElementById('configPanel').classList.contains('open');
  if(typing||comp||panelOpen) return;
  if(dragInFlight) return; // a reload here would kill the drag mid-flight
  if(typeof selection!=='undefined'&&selection.size>1) return; // a live multi-selection is work in progress
  if(typeof splitInFlight!=='undefined'&&splitInFlight) return; // a spec-split model call is running
  location.reload();
},8000);
// drag: cards between lanes, headers to rearrange, right-edge resize
const colKeys=()=>[...document.querySelectorAll('.col,.shelf')].map(c=>c.dataset.state);
function moveTicket(ids,to,before){
  const list=Array.isArray(ids)?ids:[ids];
  const body=new URLSearchParams({id:list[0]||'',ids:list.join(','),to:to});
  if(before) body.set('before',before);
  fetch('/move',{method:'POST',body:body}).then(()=>location.reload());}
// the insertion line (Circuitry parity): while a ticket drag hovers a lane,
// the line shows exactly where the drop lands — before the card under the
// pointer's midpoint, or at the end.
let dragIds=[];
// multi-select (Circuitry parity): ⌘/Ctrl-click toggles a card, Shift-click
// ranges from the anchor card within the lane; dragging any selected card
// carries the whole selection. A plain click keeps the preview behaviour.
const selection=new Set();
let suppressClickUntil=0; // a touch long-press drag just ended: swallow its click
let splitInFlight=false;
let anchorId=new URLSearchParams(location.search).get('selected');
if(anchorId)selection.add(anchorId);
function paintSelection(){document.querySelectorAll('.card[data-id]').forEach(c=>c.classList.toggle('selected',selection.has(c.dataset.id)));}
paintSelection();
// A failed spec split redirects back with ?split_error=…&msg=… (and the
// reason on the spec's trail): surface it instead of silently doing nothing.
if(new URLSearchParams(location.search).get('split_error')){
  const b=document.createElement('div');b.className='split-error';b.setAttribute('role','alert');
  b.textContent='Create backlog tickets failed: '+(new URLSearchParams(location.search).get('msg')||'the model returned no jobs')+' (recorded on the spec trail)';
  document.body.prepend(b);
  const u=new URL(location);u.searchParams.delete('split_error');u.searchParams.delete('msg');history.replaceState({},'',u.pathname+u.search+u.hash);}
document.querySelectorAll('.card[data-id]').forEach(c=>{
  c.addEventListener('click',e=>{
    if(Date.now()<suppressClickUntil)return; // touch-drag release click
    const id=c.dataset.id;
    if(e.shiftKey&&anchorId&&anchorId!==id){
      e.preventDefault();
      const col=c.closest('.col');if(!col)return;
      const ids=[...col.querySelectorAll('.card[data-id]')].map(x=>x.dataset.id);
      const a=ids.indexOf(anchorId),b=ids.indexOf(id);
      if(a>=0&&b>=0){const lo=Math.min(a,b),hi=Math.max(a,b);for(let i=lo;i<=hi;i++)selection.add(ids[i]);}
      paintSelection();return;
    }
    if(e.metaKey||e.ctrlKey){
      e.preventDefault();
      if(selection.has(id))selection.delete(id);else selection.add(id);
      anchorId=id;paintSelection();return;
    }
    if(e.target.closest('button,form,input,textarea,select'))return; // approve/triage forms keep their own clicks
    selection.clear();selection.add(id);anchorId=id;paintSelection();
    // Persist the anchor in the URL: the idle poller reloads the page
    // every few seconds, and a JS-only anchor would be lost before the
    // Shift-click that ranges from it. The navigation itself is the
    // preview load (the title is a span now, so a drag can start anywhere
    // on the card — an <a> inside a draggable card swallows dragstart).
    history.replaceState({},'',(location.pathname+'?selected='+encodeURIComponent(id)));
    location.href=(location.pathname+'?selected='+encodeURIComponent(id));
  });});
function clearInsertLine(col){const l=col.querySelector('.insert-line');if(l)l.remove();}
function insertionBefore(col,clientY){
  const cards=[...col.querySelectorAll('.card[data-id]')].filter(c=>!dragIds.includes(c.dataset.id));
  for(const c of cards){const r=c.getBoundingClientRect();if(clientY<r.top+r.height/2)return c.dataset.id;}
  return null;}
function showInsertLine(col,beforeId){
  clearInsertLine(col);
  const wrap=col.querySelector('.cards');if(!wrap)return;
  // Absolute overlay, never in-flow: inserting the line into layout shifts
  // the cards on every dragover, which destabilises Chrome's drop
  // hit-testing (releases near a card midpoint then never fire drop).
  const line=document.createElement('div');line.className='insert-line';line.setAttribute('aria-hidden','true');
  const cards=[...wrap.querySelectorAll('.card[data-id]')];
  const target=beforeId?cards.find(c=>c.dataset.id===beforeId):null;
  if(target)line.style.top=Math.max(0,target.offsetTop-4)+'px';
  else if(cards.length){const last=cards[cards.length-1];line.style.top=(last.offsetTop+last.offsetHeight+2)+'px';}
  else line.style.top='6px';
  wrap.appendChild(line);}
document.addEventListener('dragend',()=>{dragIds=[];dragInFlight=false;document.querySelectorAll('.insert-line').forEach(l=>l.remove());});
function reorder(dragKey,beforeKey){
  const keys=colKeys().filter(k=>k&&k!==dragKey);
  const at=beforeKey?keys.indexOf(beforeKey):keys.length;
  keys.splice(at<0?keys.length:at,0,dragKey); prefs({order:keys});}
document.querySelectorAll('.card[draggable="true"]').forEach(c=>{
  c.addEventListener('dragstart',e=>{
    dragInFlight=true;
    dragIds=selection.has(c.dataset.id)?[...selection]:[c.dataset.id];
    if(dragIds.length===1){selection.clear();selection.add(c.dataset.id);anchorId=c.dataset.id;paintSelection();}
    e.dataTransfer.setData('application/x-ticket',JSON.stringify(dragIds));
    e.dataTransfer.setData('text/plain',c.dataset.id);e.dataTransfer.effectAllowed='move';e.stopPropagation();});});
document.querySelectorAll('.col>h2').forEach(h=>{
  h.setAttribute('draggable','true');
  h.addEventListener('dragstart',e=>{dragInFlight=true;e.dataTransfer.setData('application/x-column',h.closest('.col').dataset.state);
    e.dataTransfer.effectAllowed='move';e.stopPropagation();});});
document.querySelectorAll('.col,.shelf').forEach(col=>{
  col.addEventListener('dragover',e=>{e.preventDefault();col.classList.add('drop');
    if(e.dataTransfer.types.includes('application/x-ticket'))e.dataTransfer.dropEffect='move';
    if(e.dataTransfer.types.includes('application/x-ticket')&&col.dataset.state!=='shipped'){
      col._insertBefore=insertionBefore(col,e.clientY);
      showInsertLine(col,col._insertBefore);}});
  col.addEventListener('dragleave',()=>{col.classList.remove('drop');clearInsertLine(col);col._insertBefore=undefined;});
  col.addEventListener('drop',e=>{
    e.preventDefault();col.classList.remove('drop');clearInsertLine(col);
    const before=col._insertBefore||null;col._insertBefore=undefined;
    const colKey=e.dataTransfer.getData('application/x-column');
    if(colKey){reorder(colKey,col.dataset.state);return;}
    let ids=[];try{const p=JSON.parse(e.dataTransfer.getData('application/x-ticket'));if(Array.isArray(p))ids=p;}catch(_){}
    if(!ids.length){const one=e.dataTransfer.getData('text/plain');if(one)ids=[one];}
    if(ids.length) moveTicket(ids,col.dataset.state,before);});});
// touch long-press drag (Circuitry parity): HTML5 drag never fires for a
// finger, so a TOUCH pointerdown arms a ~380ms press-and-hold (≤12px drift;
// more = the user meant to scroll, and the arm cancels). Armed: the card
// dims, a ghost follows the finger, the hovered lane highlights with the
// usual insertion line, and release commits through moveTicket — collapsed
// lanes and shelf strips included (append). Mouse/pen keep the native
// drag above: it starts immediately, long-press or not.
document.querySelectorAll('.card[draggable="true"]').forEach(c=>{
  c.addEventListener('pointerdown',e=>{
    if(e.pointerType!=='touch')return;
    c.draggable=false;
    // touch-action is snapshotted when the gesture starts: 'none' set here,
    // synchronously in pointerdown, is what stops the browser claiming the
    // gesture for scrolling on the first move (setting it at arm time is too
    // late — verified in headless Chrome: pointercancel mid-drag). The
    // scroll that costs is repaid in onMove: pre-arm movement (scroll
    // intent) scrolls the lane/board containers by finger delta instead.
    c.style.touchAction='none';
    const sx=e.clientX,sy=e.clientY;
    let armed=false,ghost=null,lastCol=null,scrolling=false,lastX=sx,lastY=sy;
    const boardEl=document.getElementById('board');
    const scroller=(boardEl&&boardEl.classList.contains('list-mode'))?boardEl:c.closest('.cards');
    const cleanup=()=>{clearTimeout(timer);
      document.removeEventListener('pointermove',onMove);
      document.removeEventListener('pointerup',onUp);
      document.removeEventListener('pointercancel',onUp);
      if(ghost){ghost.remove();ghost=null;}
      document.querySelectorAll('.insert-line').forEach(l=>l.remove());
      if(lastCol){lastCol.classList.remove('drop');lastCol=null;}
      c.classList.remove('drag-armed');c.style.touchAction='';c.style.opacity='';c.draggable=true;dragInFlight=false;};
    const onMove=ev=>{
      if(!armed){
        if(!scrolling&&Math.hypot(ev.clientX-sx,ev.clientY-sy)<=12)return;
        // Scroll intent (moved before the hold armed): repay the scroll
        // touch-action:none just took away, by finger delta.
        scrolling=true;clearTimeout(timer);
        const mdx=ev.clientX-lastX,mdy=ev.clientY-lastY;lastX=ev.clientX;lastY=ev.clientY;
        if(scroller)scroller.scrollTop-=mdy;
        if(boardEl)boardEl.scrollLeft-=mdx;
        return;}
      ev.preventDefault();
      if(ghost){ghost.style.left=(ev.clientX+12)+'px';ghost.style.top=(ev.clientY+12)+'px';}
      const el=document.elementFromPoint(ev.clientX,ev.clientY);
      const col=el&&el.closest?el.closest('.col,.shelf'):null;
      if(lastCol&&lastCol!==col){lastCol.classList.remove('drop');lastCol=null;}
      if(col){col.classList.add('drop');lastCol=col;
        if(col.dataset.state!=='shipped'&&col.querySelector('.cards')){col._insertBefore=insertionBefore(col,ev.clientY);showInsertLine(col,col._insertBefore);}
        else col._insertBefore=null;
        const b=document.getElementById('board');if(b){const r=b.getBoundingClientRect();
          if(ev.clientX<r.left+40)b.scrollLeft-=14;else if(ev.clientX>r.right-40)b.scrollLeft+=14;
          if(ev.clientY<r.top+40)b.scrollTop-=14;else if(ev.clientY>r.bottom-40)b.scrollTop+=14;}}
      else document.querySelectorAll('.insert-line').forEach(l=>l.remove());};
    const onUp=ev=>{
      const wasArmed=armed;
      let hitCol=null,hitBefore=null;
      if(wasArmed&&ev.type==='pointerup'){
        const el=document.elementFromPoint(ev.clientX,ev.clientY);
        hitCol=el&&el.closest?el.closest('.col,.shelf'):null;
        if(hitCol)hitBefore=hitCol._insertBefore||null;}
      cleanup();
      if(wasArmed){suppressClickUntil=Date.now()+600;
        if(hitCol)moveTicket(dragIds.length?dragIds:[c.dataset.id],hitCol.dataset.state,hitBefore);}};
    const timer=setTimeout(()=>{
      armed=true;dragInFlight=true;
      dragIds=selection.has(c.dataset.id)?[...selection]:[c.dataset.id];
      if(dragIds.length===1){selection.clear();selection.add(c.dataset.id);anchorId=c.dataset.id;paintSelection();}
      c.classList.add('drag-armed');c.style.touchAction='none';c.style.opacity='.5';
      try{c.setPointerCapture(e.pointerId);}catch(_){}
      if(navigator.vibrate)navigator.vibrate(15);
      ghost=document.createElement('div');ghost.className='touch-ghost';
      const ttl=c.querySelector('.ttl-link');
      ghost.textContent=dragIds.length>1?dragIds.length+' tickets':((ttl&&ttl.textContent)||c.dataset.id);
      document.body.appendChild(ghost);
      ghost.style.left=(e.clientX+12)+'px';ghost.style.top=(e.clientY+12)+'px';
      document.addEventListener('pointermove',onMove);
      document.addEventListener('pointerup',onUp);
      document.addEventListener('pointercancel',onUp);},380);
    document.addEventListener('pointermove',onMove);
    document.addEventListener('pointerup',onUp);
    document.addEventListener('pointercancel',onUp);});});
document.querySelectorAll('.resize').forEach(r=>r.addEventListener('pointerdown',e=>{
  e.preventDefault();e.stopPropagation();
  const col=r.closest('.col');const x0=e.clientX;const w0=col.getBoundingClientRect().width;
  const mv=ev=>{col.style.width=Math.max(160,Math.round(w0+ev.clientX-x0))+'px';col.style.flexBasis=col.style.width;};
  const up=ev=>{document.removeEventListener('pointermove',mv);document.removeEventListener('pointerup',up);
    prefs({widths:{[col.dataset.state]:Math.max(160,Math.round(w0+ev.clientX-x0))}});};
  document.addEventListener('pointermove',mv);document.addEventListener('pointerup',up);}));
// card context menu (Circuitry parity): right-click a card — Send to
// station (queued tickets), Create backlog tickets (specs, the AI split),
// Duplicate, Decline, Delete. The menu is raised on the card, so its
// actions act on that ticket.
let ctxMenu=null;
function closeCtx(){if(ctxMenu){ctxMenu.remove();ctxMenu=null;}}
document.addEventListener('click',e=>{if(ctxMenu&&!ctxMenu.contains(e.target))closeCtx();});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeCtx();});
function ctxPost(path,fields){return fetch(path,{method:'POST',body:new URLSearchParams(fields)}).then(()=>location.reload());}
function ctxItem(label,fn,color,title,badge){
  const b=document.createElement('button');b.type='button';b.className='ctx-item';b.textContent=label;
  if(color)b.style.color=color;if(title)b.title=title;
  b.addEventListener('click',()=>{closeCtx();fn();});
  if(badge){const s=document.createElement('span');s.className='ai-badge';s.textContent=badge;b.appendChild(s);}
  return b;}
document.querySelectorAll('.card[data-id]').forEach(c=>{
  c.addEventListener('contextmenu',e=>{
    e.preventDefault();
    if(Date.now()<suppressClickUntil)return; // long-press fired this, not a menu request
    closeCtx();
    const id=c.dataset.id, col=c.closest('.col'), colState=col?col.dataset.state:'';
    const menu=document.createElement('div');menu.className='ctxmenu';menu.setAttribute('role','menu');
    const sep=()=>{const d=document.createElement('div');d.className='ctx-sep';menu.appendChild(d);};
    if(colState==='queued'&&c.dataset.kind==='ticket'&&STATIONS.length){
      const h=document.createElement('div');h.className='ctx-head';h.textContent='Send to station';menu.appendChild(h);
      STATIONS.forEach(st=>menu.appendChild(ctxItem(st,()=>ctxPost('/dispatch',{id:id,station:st}),null,'Run the walk from '+st+' — the stations before it are skipped')));
      sep();
    }
    if(c.dataset.kind==='spec'||colState==='specs'){
      menu.appendChild(ctxItem('✦ Create backlog tickets',()=>{c.classList.add('splitting');splitInFlight=true;
        const tl=c.querySelector('.topline');
        if(tl&&!tl.querySelector('[data-split-spin]')){const s=document.createElement('span');s.className='spinner';s.dataset.splitSpin='1';s.title='Creating backlog tickets…';tl.prepend(s);}
        ctxPost('/spec-split',{id:id}).finally(()=>{splitInFlight=false;});},'#90AAE4',"Run a harness on this spec (the board's model): it reads the board and files the spec's jobs into Backlog",'AI'));
      sep();
    }
    // Move (Circuitry parity, 2026-12-13): the OTHER lanes only — the
    // phone's lane-change, since dragging is a mouse gesture. Picking one
    // moves the ticket, uncollapses the target lane if it is a shelf strip
    // (the ticket would land invisible inside it), and lands with that lane
    // scrolled into view: sessionStorage survives the reload every board
    // action ends in (moveTicket reloads), and the boot scroll at the foot
    // of this script consumes it. Inline-expanding submenu (a fly-out would
    // clip at the screen edge on a phone).
    const laneEls=[...document.querySelectorAll('.col[data-state],.shelf[data-state]')]
      .filter(el=>el.dataset.state&&el.dataset.state!==colState);
    if(laneEls.length){
      const moveBtn=document.createElement('button');moveBtn.type='button';moveBtn.className='ctx-item';
      moveBtn.setAttribute('role','menuitem');moveBtn.setAttribute('aria-expanded','false');
      moveBtn.title='Move to another lane';
      moveBtn.innerHTML="<span style='flex:1'>Move</span><span aria-hidden='true'>›</span>";
      const moveSub=document.createElement('div');moveSub.style.display='none';moveSub.setAttribute('role','menu');
      moveBtn.addEventListener('click',e=>{e.stopPropagation();
        const open=moveSub.style.display!=='none';
        moveSub.style.display=open?'none':'block';
        moveBtn.setAttribute('aria-expanded',String(!open));});
      moveBtn.addEventListener('mouseenter',()=>{
        moveSub.style.display='block';moveBtn.setAttribute('aria-expanded','true');});
      laneEls.forEach(el=>{
        const st=el.dataset.state;
        const h=el.querySelector('h2');
        const vn=el.querySelector('.vname');
        const b=document.createElement('button');b.type='button';b.className='ctx-item';
        b.style.paddingLeft='26px';b.textContent=(h&&h.dataset.label)||(vn&&vn.textContent)||st;
        b.addEventListener('click',()=>{closeCtx();
          try{sessionStorage.setItem('cf-scroll-lane',st);}catch(_){}
          if(el.classList.contains('shelf')||COLLAPSED.includes(st)){
            fetch('/api/prefs',{method:'POST',headers:{'Content-Type':'application/json'},
              body:JSON.stringify({collapsed:COLLAPSED.filter(k=>k!==st)})})
              .then(()=>moveTicket(id,st,null),()=>moveTicket(id,st,null));
          }else moveTicket(id,st,null);});
        moveSub.appendChild(b);});
      menu.appendChild(moveBtn);menu.appendChild(moveSub);
      const moveSep=document.createElement('div');moveSep.className='ctx-sep';menu.appendChild(moveSep);
    }
    menu.appendChild(ctxItem('Duplicate',()=>ctxPost('/duplicate',{id:id})));
    menu.appendChild(ctxItem('Decline',()=>ctxPost('/decline',{id:id}),'#FDE89A'));
    menu.appendChild(ctxItem('Delete',()=>ctxPost('/delete',{id:id}),'#E36558'));
    document.body.appendChild(menu);ctxMenu=menu;
    menu.style.left=Math.max(4,Math.min(e.clientX,innerWidth-menu.offsetWidth-8))+'px';
    menu.style.top=Math.max(4,Math.min(e.clientY,innerHeight-menu.offsetHeight-8))+'px';
  });});
document.getElementById('addlist').addEventListener('click',()=>{
  const name=prompt('New list name'); if(!name) return;
  fetch('/lists',{method:'POST',body:new URLSearchParams({name:name})}).then(()=>location.reload());});
// preview: notes Edit/View toggle + layout (beside/below)
document.getElementById('noteseditbtn')?.addEventListener('click',()=>{
  const v=document.getElementById('notesView'),e=document.getElementById('notesEdit');
  if(!v||!e) return;
  const editing=e.style.display!=='none';
  e.style.display=editing?'none':''; v.style.display=editing?'':'none';
  document.getElementById('noteseditbtn').textContent=editing?'Edit':'View';});
document.getElementById('pvlayout')?.addEventListener('click',()=>{
  document.querySelector('main')?.classList.toggle('below');});
// A Move just landed (its target lane was stashed across the reload in
// sessionStorage): bring that lane into view and flash it, so the eye finds
// the ticket it just moved — on a phone the lane may be a screenful right.
try{
  const lane=sessionStorage.getItem('cf-scroll-lane');
  if(lane){sessionStorage.removeItem('cf-scroll-lane');
    const q='[data-state="'+lane.replace(/["\\]/g,'\\$&')+'"]';
    const el=document.querySelector('.col'+q)||document.querySelector('.shelf'+q);
    if(el){el.scrollIntoView({behavior:'smooth',inline:'start',block:'nearest'});
      el.classList.add('drop');setTimeout(()=>el.classList.remove('drop'),1600);}}}catch(_){}
""".strip()


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def format_token_count(n: Any) -> str:
    """One side of the token-usage footer: millions to two decimals once
    the count is worth them (50,000 → "0.05m"), thousands below that,
    the raw count under a thousand. Mirrors Circuitry's
    formatCompactTokens (lib/factory/token-usage.ts)."""
    try:
        v = max(0, int(n or 0))
    except (TypeError, ValueError):
        v = 0
    if v >= 10_000:
        return "%.2fm" % (v / 1_000_000)
    if v >= 1_000:
        return "%dk" % round(v / 1_000)
    return str(v)


def _token_usage_pair(usage: Any) -> Dict[str, int]:
    """A stored tokenUsage record → {"input": int, "output": int} (junk → zeros)."""
    if not isinstance(usage, dict):
        return {"input": 0, "output": 0}
    def _n(*keys: str) -> int:
        for key in keys:
            value = usage.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return int(value)
        return 0
    return {"input": _n("input", "promptTokens", "prompt_tokens", "prompt"),
            "output": _n("output", "completionTokens", "completion_tokens", "completion")}


def format_token_usage(usage: Any) -> str:
    """The footer reading: input/output, e.g. "0.05m/1.25m"."""
    pair = _token_usage_pair(usage)
    return "%s/%s" % (format_token_count(pair["input"]), format_token_count(pair["output"]))


# The mark the plant serves at /logo.png: Circuitry's actual header logo
# (logo-white.png, copied into assets/) served byte-for-byte by Python.
# The SVG below is only a fallback if the asset is ever missing.
_LOGO_PNG: Optional[bytes] = None
try:
    _LOGO_PNG = (Path(__file__).parent / "assets" / "logo-white.png").read_bytes()
except OSError:
    _LOGO_PNG = None

_JIRA_PNG: Optional[bytes] = None
try:
    _JIRA_PNG = (Path(__file__).parent / "assets" / "jira.png").read_bytes()
except OSError:
    _JIRA_PNG = None
_LOGO_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64' viewBox='0 0 64 64'>"
    "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
    "<stop offset='0' stop-color='#22c3e6'/><stop offset='1' stop-color='#9b5cf5'/>"
    "</linearGradient></defs>"
    "<path d='M 49.2 19.9 A 21 21 0 1 0 49.2 44.1' fill='none' stroke='url(#g)' "
    "stroke-width='11' stroke-linecap='round'/>"
    "<circle cx='35.6' cy='11.3' r='8' fill='#22b8e6'/><circle cx='35.6' cy='11.3' r='3.4' fill='#111113'/>"
    "<circle cx='35.6' cy='52.7' r='8' fill='#a15ff5'/><circle cx='35.6' cy='52.7' r='3.4' fill='#111113'/>"
    "</svg>"
)


class BoardConfig:
    """The factory config the served board edits — one JSON file in the project.

    Keys mirror Circuitry's FactoryConfigPanel/config-core so the same
    vocabulary travels both ways. Credentials are never stored here (env).
    """

    def __init__(self, path: Optional[Any] = None) -> None:
        self.path = Path(path).expanduser() if path else None
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = {}
        if self.path is not None and self.path.is_file():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                self._data = {}

    def all(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def reload(self) -> Dict[str, Any]:
        if self.path is not None and self.path.is_file():
            try:
                with self._lock:
                    self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass
        return self.all()

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def save(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            # Re-read before merging: several writers share this file
            # (board panel, factory reporter); a stale in-memory copy
            # must never clobber a fresher on-disk config.
            if self.path is not None and self.path.is_file():
                try:
                    self._data = json.loads(self.path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    pass
            self._data.update(values)
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            return json.loads(json.dumps(self._data))

    def lane_names(self) -> Dict[str, str]:
        names = self.get("laneNames") or {}
        return {k: v for k, v in names.items() if v} if isinstance(names, dict) else {}

    def list_names(self) -> Dict[str, str]:
        names = self.get("listNames") or {}
        return {k: v for k, v in names.items() if v} if isinstance(names, dict) else {}

    def custom_lists(self) -> List[str]:
        raw = self.get("customLists")
        names = [str(x) for x in raw] if isinstance(raw, list) else []
        if "Backlog" not in names:
            names.insert(0, "Backlog")
        return names

    def ensure_review_lanes(self) -> List[str]:
        """Seed the receiver's review lanes from declared fleet
        relationships: every review relationship this board receives gets a
        lane — its declared name, else one named after the sender — so the
        right lanes appear without hand-editing board config."""
        cfg = self.reload()
        fleet = cfg.get("fleet") if isinstance(cfg.get("fleet"), dict) else {}
        rels = normalise_relationships(fleet.get("relationships"))
        if not rels:
            return self.custom_lists()
        names = [str(x) for x in (cfg.get("customLists") or []) if isinstance(x, str)]
        changed = False
        for rel in rels:
            if rel.get("kind") != "review":
                continue
            lane = rel.get("lane") or review_lane_name(fleet, rel.get("peer") or "")
            if lane and lane not in names:
                names.append(lane)
                changed = True
        if changed:
            self.save({"customLists": names})
        return names

    def collapsed(self) -> List[str]:
        raw = self.get("collapsedColumns")
        return [str(x) for x in raw] if isinstance(raw, list) else []

    def board_display_mode(self) -> str:
        value = self.get("boardDisplayMode")
        return value if value in ("list", "kanban") else "kanban"

    def board_display_mode_explicit(self) -> bool:
        # True once the user picked a mode with the header switch. Until
        # then the phone layout defaults to list (client-side boot rule).
        return self.get("boardDisplayMode") in ("list", "kanban")

    def token_usage(self) -> Dict[str, int]:
        """The factory's cumulative tokens-in/out tally (plant-written,
        board-read; see Factory._record_token_usage)."""
        return _token_usage_pair(self.get("tokenUsage"))

    def show_token_usage(self) -> bool:
        """The opt-in footer (`showTokenUsage`): default off."""
        return self.get("showTokenUsage") is True

    def board_theme(self) -> str:
        # Two states only (owner): stored "light" stays light; anything else
        # (including a legacy "auto") is dark.
        return "light" if self.get("boardTheme") == "light" else "dark"

    def column_order(self) -> List[str]:
        raw = self.get("columnOrder")
        return [str(x) for x in raw] if isinstance(raw, list) else []

    def lane_widths(self) -> Dict[str, int]:
        raw = self.get("laneWidths")
        if not isinstance(raw, dict):
            return {}
        out: Dict[str, int] = {}
        for k, v in raw.items():
            try:
                out[str(k)] = int(v)
            except (TypeError, ValueError):
                pass
        return out

    def integrations(self) -> Dict[str, Any]:
        raw = self.get("integrations") or {}
        return raw if isinstance(raw, dict) else {}

    def connected_lanes(self) -> List[str]:
        lanes: List[str] = []
        integrations = self.integrations()
        if (integrations.get("github") or {}).get("enabled"):
            lanes.append("github")
        jira = integrations.get("jira") or {}
        if jira.get("enabled") and jira.get("site") and jira.get("project"):
            lanes.append("jira")
        return lanes


class BoardServer:
    """Serves one board over HTTP. Start/stop with the plant's serve()."""

    def __init__(self, board: Any, *, password: Optional[str] = None,
                 config: Optional[BoardConfig] = None, project_label: Optional[str] = None,
                 queue: Optional[Dict[str, Any]] = None,
                 on_pause: Optional[Any] = None, on_resume: Optional[Any] = None,
                 is_paused: Optional[Any] = None, board_name: Optional[str] = None,
                 username: Optional[str] = None,
                 station_names: Optional[List[str]] = None,
                 on_spec_split: Optional[Any] = None,
                 users: Optional[Dict[str, Any]] = None,
                 oidc: Optional[Dict[str, Any]] = None,
                 fleet_config: Optional[Dict[str, Any]] = None,
                 fleet_descriptor: Optional[Any] = None,
                 fleet_events: Optional[Any] = None,
                 fleet_token: Optional[str] = None,
                 fleet_action_hook: Optional[Any] = None) -> None:
        self.board = board
        #: Plant-side hook for fleet actions the board cannot apply itself
        #: (``release.trigger`` runs the plant's then-steps after a review
        #: grant; the factory wires ``Plant._release_trigger`` here).
        self._fleet_action_hook = fleet_action_hook
        self.password = password
        #: Per-user passwords with roles: {username: (password, "operator"|"viewer")}.
        #: Viewers can read the board; every POST (moves, dispositions,
        #: config) is operator-only. When set, login is per-user and the
        #: shared `password=` applies to nobody.
        self.users: Dict[str, Any] = dict(users or {})
        #: SSO: {"issuer", "audience", "jwks_url"?, "role_claim"?} — an
        #: `Authorization: Bearer <IdP token>` header authenticates beside
        #: (or instead of) the cookie login; the role comes from the
        #: verified token's role claim (default least-privilege viewer).
        self.oidc: Dict[str, Any] = dict(oidc or {})
        self._jwks_cache: Dict[str, Any] = {"kid": None, "doc": None}
        for _name, _entry in self.users.items():
            _pw, _role = _entry
            if _role not in ("operator", "viewer"):
                raise ValueError(
                    "board user %r role must be 'operator' or 'viewer', got %r" % (_name, _role))
        self.config = config or BoardConfig()
        self.project_label = project_label
        self.queue = queue or {}
        self.on_pause = on_pause
        self.on_resume = on_resume
        self.is_paused = is_paused
        self.board_name = board_name
        self.username = username
        #: Pipeline station names for the card menu's "Send to station".
        self.station_names = list(station_names or [])
        #: The plant's spec-split run (the Specs menu's "Create backlog
        #: tickets"); None when this server has no plant behind it.
        self.on_spec_split = on_spec_split
        #: Fleet identity + providers (the plant supplies these; a bare
        #: BoardServer falls back to a descriptor built from fleet_config).
        self.fleet_config = normalise_fleet_config(fleet_config, self.display_name()) \
            if fleet_config is not None else None
        self._fleet_descriptor_provider = fleet_descriptor
        self._fleet_events = fleet_events
        self._fleet_token_explicit = fleet_token
        self._fleet_actions_seen: set = set()
        self._sessions: Dict[str, Dict[str, str]] = {}  # token -> {role, user}
        self._lock = threading.Lock()
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def oidc_claims(self, token: str) -> Optional[Dict[str, Any]]:
        """Verified OIDC claims for a bearer token, or None. JWKS is
        cached per kid; an unknown kid refetches once (key rotation)."""
        if not self.oidc or not token:
            return None
        from . import oidc as _oidc_mod

        issuer = self.oidc.get("issuer")
        jwks_url = self.oidc.get("jwks_url") or (
            str(issuer).rstrip("/") + "/.well-known/jwks.json" if issuer else None)
        doc = self._jwks_cache.get("doc")
        claims = _oidc_mod.verify_token(
            token, issuer=issuer, audience=self.oidc.get("audience"),
            jwks=doc, jwks_url=jwks_url)
        if claims is None and jwks_url:
            try:
                doc = _oidc_mod.fetch_jwks(jwks_url)
            except Exception:
                return None
            self._jwks_cache["doc"] = doc
            claims = _oidc_mod.verify_token(
                token, issuer=issuer, audience=self.oidc.get("audience"), jwks=doc)
        return claims

    def display_name(self) -> str:
        """The wordmark text: board-edited config, else factory(board_name=), else CircuitFlow."""
        return str(self.config.get("boardName") or self.board_name or "CircuitFlow")

    def expected_username(self) -> str:
        """The login username: board-edited config, else factory(board_username=), else operator."""
        return str(self.config.get("username") or self.username or "operator")

    @property
    def url(self) -> Optional[str]:
        if self._httpd is None:
            return None
        host, port = self._httpd.server_address[:2]
        display = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        return "http://%s:%d" % (display, port)

    # -- column model ----------------------------------------------------------

    def _columns(self) -> List[Dict[str, Any]]:
        cfg = self.config.reload()
        tickets = self.board.list()
        by_id = {t["id"]: t for t in tickets}
        connected = self.config.connected_lanes()
        list_names = self.config.list_names()
        lane_names = self.config.lane_names()
        customs = self.config.custom_lists()
        columns: List[Dict[str, Any]] = [
            {"key": "specs", "name": list_names.get("specs", "Specs"), "tint": "#AA7B54",
             "owner": "human", "items": [], "glyph": "▦", "system": True},
        ]
        if "github" in connected:
            columns.append({"key": "github", "name": list_names.get("github", "Issues"),
                            "tint": "#a1a1aa", "owner": None, "items": [], "provider": "github", "system": True})
        if "jira" in connected:
            columns.append({"key": "jira", "name": list_names.get("jira", "Jira"),
                            "tint": "#a1a1aa", "owner": None, "items": [], "provider": "jira",
                            "glyph": "▣", "system": True})
        for name in customs:
            columns.append({"key": "custom:%s" % name, "name": list_names.get("custom:%s" % name, name),
                            "tint": "#a1a1aa", "owner": None, "items": [], "system": False})
        columns += [
            {"key": "triage", "name": list_names.get("triage", "Triage"), "tint": "#90AAE4",
             "owner": "human", "items": [], "glyph": "⤓", "system": True, "extra": "✎ ✉ ⚙ 👤"},
            {"key": "queued", "name": list_names.get("queued", "Queued"), "tint": "#90AAE4",
             "owner": "factory", "items": [], "system": True, "extra": "→ ⚙ Inbox"},
        ]
        derived_glyphs = {"in-flight": "◎", "review": "⚠", "done": "✓"}
        for state, default_name, tint, owner in _DERIVED:
            columns.append({"key": state, "name": lane_names.get(state, default_name),
                            "tint": tint, "owner": owner, "items": [],
                            "glyph": derived_glyphs.get(state, ""), "system": True})
        columns.append({"key": "shipped", "name": "Shipped", "tint": "#98BE84",
                        "owner": None, "items": [], "glyph": "🚀", "system": True,
                        "releases": self._releases()})
        for ticket in tickets:
            if ticket.get("declined"):
                continue  # declined from the card menu: off the board, kept in the store
            col = next((c for c in columns if c["key"] == self._column_for(ticket, connected)), None)
            if col is not None:
                col["items"].append(ticket)
        for col in columns:  # the lane's dragged order (stable for unstamped tickets)
            col["items"].sort(key=lambda t: t["order"] if isinstance(t.get("order"), (int, float))
                              and not isinstance(t.get("order"), bool) else float("inf"))
        order = self.config.column_order()
        if order:
            rank = {key: i for i, key in enumerate(order)}
            columns.sort(key=lambda c: rank.get(c["key"], len(rank)))
        return columns

    @staticmethod
    def _column_for(ticket: Dict[str, Any], connected: List[str]) -> str:
        state = ticket.get("state", "queued")
        # Derived lanes win over the shelf a ticket came from: a Backlog
        # ticket moved to Triage keeps list="Backlog" in its record, and
        # must still render in Triage, not back in Backlog.
        if state in ("in-flight", "review", "done", "triage"):
            return state
        listed = str(ticket.get("list") or "")
        if listed in ("github", "jira") and listed in connected:
            return listed
        if listed.startswith("custom:"):
            return listed
        if listed.lower() == "backlog" or listed == "Backlog":
            return "custom:Backlog"
        if ticket.get("kind") == "spec" or listed == "specs":
            return "specs"
        if listed == "triage":
            return "triage"
        return "queued"

    def _releases(self) -> List[Dict[str, Any]]:
        releases = []
        for report in self.board.reports():
            done = [tid for tid, status in (report.get("tickets") or {}).items() if status == "done"]
            manual = report.get("tickets_manual") or []
            ids = manual or done
            if ids:
                releases.append({"label": report.get("label") or ("Manual push" if report.get("manual") else "Push"),
                                 "tickets": ids, "pass_id": report.get("pass_id", "")})
        return releases[-50:]

    # -- moves (shared by drag, buttons, and tests) ---------------------------

    def _guard_fleet_owned(self, ticket: Dict[str, Any]) -> None:
        """Strict backlog mode: while disconnected from the Fleet Manager
        that owns Specs/Backlog, shelf-stock edits locally are refused
        (cached mode, the default, lets them ride the next sync)."""
        if str(self.config.get("fleetBacklogMode") or "") != "strict":
            return
        prov = ticket.get("fleet") if isinstance(ticket.get("fleet"), dict) else {}
        if not prov or str(ticket.get("list") or "").lower() not in ("backlog", "specs"):
            return
        last = self.config.get("fleetLastSyncAt")
        if last and time.time() - float(last) < 120:
            return
        raise ValueError("this item is owned by the Fleet Manager and the "
                         "factory is disconnected (strict backlog mode)")

    @staticmethod
    def _with_actor(row: Dict[str, Any], actor: Optional[str]) -> Dict[str, Any]:
        """The audit: a human row names the logged-in user who made it."""
        return {**row, "actor": actor} if actor else row

    def move(self, ticket_id: str, to_state: str, actor: Optional[str] = None) -> Dict[str, Any]:
        ticket = self.board.get(ticket_id)
        if ticket is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        self._guard_fleet_owned(ticket)
        trail: Dict[str, Any] = {"event": "manual-move", "to": to_state, "via": "served-board"}
        if to_state == "in-flight" and ticket.get("state") == "queued":
            lanes = [t.get("lane") for t in self.board.list("in-flight")]
            next_lane = 1 + max([x for x in lanes if isinstance(x, int)] or [-1])
            return self.board.claim(ticket_id, lane=next_lane)
        if to_state == "review":
            trail = {"event": "gate-park", "via": "served-board", "manual": True}
        if to_state == "done" and ticket.get("state") == "review":
            trail = {"event": "gate-dispose", "disposition": "done", "via": "served-board"}
        if to_state == "triage" and ticket.get("state") == "review":
            trail = {"event": "gate-dispose", "disposition": "triage", "via": "served-board"}
        fields: Dict[str, Any] = {}
        if to_state == "triage":
            fields["list"] = "triage"  # keep the shelf field honest with the state
        if actor:
            trail = {**trail, "actor": actor}
        return self.board.update(ticket_id, state=to_state, trail=trail, **fields)

    def move_to_column(self, ticket_id: str, column: str, actor: Optional[str] = None) -> Dict[str, Any]:
        ticket = self.board.get(ticket_id)
        if ticket is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        self._guard_fleet_owned(ticket)
        if column == "shipped":
            if ticket.get("state") != "done":
                raise ValueError("only Approved tickets can be filed as a release")
            return self.board.report({"manual": True, "label": "Manual push",
                                      "tickets_manual": [ticket_id], "at": time.time()})  # type: ignore[return-value]
        source_list = str(ticket.get("list") or "")
        if source_list in ("github", "jira") and column not in ("github", "jira"):
            # Dragging an issue onto a lane takes it on: a factory ticket is
            # created where it lands; the mirror entry stays.
            new_id = "%s-taken" % ticket_id
            if self.board.get(new_id) is not None:
                new_id = "%s-taken-%s" % (ticket_id, uuid.uuid4().hex[:4])
            created = dict(ticket)
            created.pop("id", None)
            created.update({"id": new_id, "state": "queued", "list": _list_for_column(column),
                            "trail": [self._with_actor({"event": "promoted", "from": source_list,
                                                        "to": column, "via": "served-board"}, actor)]})
            if column == "queued":
                if self.queue.get("status"):
                    created["status"] = self.queue["status"]
                if self.queue.get("label"):
                    created["labels"] = sorted(set(created.get("labels") or []) | {self.queue["label"]})
            return self.board.add(created)
        if column in ("in-flight", "review", "done", "triage"):
            return self.move(ticket_id, column, actor=actor)
        if column == "queued":
            # Queued is the feed: stamp the queue's status/label so the plant
            # claims it next poll, exactly like a promoted mirror issue.
            fields: Dict[str, Any] = {}
            if self.queue.get("status"):
                fields["status"] = self.queue["status"]
            if self.queue.get("label"):
                fields["labels"] = sorted(set(ticket.get("labels") or []) | {self.queue["label"]})
            return self.board.update(ticket_id, state="queued", list="queued",
                                     trail=self._with_actor({"event": "manual-move", "to": "queued",
                                                             "via": "served-board"}, actor), **fields)
        if column == "specs":
            return self.board.update(ticket_id, state="queued", list="specs", kind="spec",
                                     trail=self._with_actor({"event": "manual-move", "to": "specs",
                                                             "via": "served-board"}, actor))
        if column.startswith("custom:"):
            name = column[len("custom:"):]
            return self.board.update(ticket_id, state="queued", list=name,
                                     trail=self._with_actor({"event": "manual-move", "to": column,
                                                             "via": "served-board"}, actor))
        if column == "backlog":
            return self.board.update(ticket_id, state="queued", list="Backlog",
                                     trail={"event": "manual-move", "to": "backlog", "via": "served-board"})
        raise ValueError("cannot drop a ticket onto lane %r" % column)

    def reorder(self, ticket_id: str, column: str, before_id: Optional[str] = None) -> Dict[str, Any]:
        """Drop one ticket into `column` before `before_id` (None = the end)."""
        return self.reorder_many([ticket_id], column, before_id)

    def reorder_many(self, ticket_ids: List[str], column: str,
                     before_id: Optional[str] = None, actor: Optional[str] = None) -> Dict[str, Any]:
        """Drop a selection of tickets into `column` at `before_id`, as a block.

        Circuitry parity (InboxEditor's insertion line + multi-select drag):
        intra-lane drags re-sequence only; cross-lane drags move (promoting
        mirror issues) and then take their place — the dragged tickets keep
        their relative order and land together at the insertion point. The
        lane's sequence is stamped as `order` on every ticket in it, so the
        rendered order, a restart, and the claim order all agree. Shipped
        takes no position — a drop there releases each ticket, as before.
        """
        ids_in = [str(t) for t in ticket_ids if str(t)]
        if not ids_in:
            raise ValueError("no ticket to move")
        if column == "shipped":
            result: Dict[str, Any] = {}
            for ticket_id in ids_in:
                result = self.move_to_column(ticket_id, column, actor=actor)
            return result
        for ticket_id in ids_in:
            if self.board.get(ticket_id) is None:
                raise KeyError("no such ticket: %r" % ticket_id)
        col_of: Dict[str, str] = {}
        for col in self._columns():
            for item in col["items"]:
                col_of[item["id"]] = col["key"]
        effective: List[str] = []
        for ticket_id in ids_in:
            if col_of.get(ticket_id) == column:
                effective.append(ticket_id)
            else:
                moved = self.move_to_column(ticket_id, column, actor=actor)
                effective.append(str(moved["id"]) if isinstance(moved, dict) and moved.get("id")
                                   else ticket_id)  # a promoted mirror's new ticket
        col = next((c for c in self._columns() if c["key"] == column), None)
        if col is None:
            raise ValueError("no such lane: %r" % column)
        dest = [t["id"] for t in col["items"] if t["id"] not in effective]
        block = [tid for tid in effective if tid not in dest and tid in {t["id"] for t in col["items"]}]
        at = dest.index(before_id) if before_id in dest else len(dest)
        ids = dest[:at] + block + dest[at:]
        for index, tid in enumerate(ids):
            current_ticket = self.board.get(tid)
            if current_ticket is not None and current_ticket.get("order") != index:
                self.board.update(tid, order=index)
        return self.board.get(block[-1]) if block else {}

    # -- card context-menu actions (Circuitry parity) -------------------------

    def duplicate_ticket(self, ticket_id: str) -> Dict[str, Any]:
        ticket = self.board.get(ticket_id)
        if ticket is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        copy = dict(ticket)
        copy.pop("id", None)
        copy.pop("declined", None)
        new_id = "%s-copy" % ticket_id
        if self.board.get(new_id) is not None:
            new_id = "%s-copy-%s" % (ticket_id, uuid.uuid4().hex[:4])
        copy["id"] = new_id
        copy["trail"] = [{"event": "duplicated", "from": ticket_id, "via": "served-board"}]
        return self.board.add(copy)

    def decline_ticket(self, ticket_id: str) -> Dict[str, Any]:
        if self.board.get(ticket_id) is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        return self.board.update(
            ticket_id, declined={"reason": "declined from card menu", "at": time.time()},
            trail={"event": "declined", "reason": "declined from card menu", "via": "served-board"})

    def delete_ticket(self, ticket_id: str) -> None:
        if self.board.get(ticket_id) is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        delete = getattr(self.board, "delete", None)
        if not callable(delete):
            raise ValueError("this board does not support delete: %r" % type(self.board).__name__)
        delete(ticket_id)

    def dispatch_ticket(self, ticket_id: str, station: str) -> Dict[str, Any]:
        """Send a queued ticket into the walk at `station` (upstream skipped)."""
        if station not in self.station_names:
            raise ValueError("no such station: %r" % station)
        ticket = self.board.get(ticket_id)
        if ticket is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        if ticket.get("state") != "queued" or ticket.get("kind") == "spec":
            raise ValueError("only queued tickets can be sent to a station")
        self.move_to_column(ticket_id, "queued")
        return self.board.update(
            ticket_id, dispatch={"station": station, "at": time.time()},
            trail={"event": "dispatch", "station": station, "via": "served-board"})

    def spec_split(self, ticket_id: str) -> List[str]:
        """Run the plant's spec-split harness; returns the filed ticket ids."""
        if self.on_spec_split is None:
            raise ValueError("spec split needs a plant model — this board was served without one")
        ticket = self.board.get(ticket_id)
        if ticket is None:
            raise KeyError("no such ticket: %r" % ticket_id)
        if ticket.get("kind") != "spec" and str(ticket.get("list") or "").lower() != "specs":
            raise ValueError("only a spec can be split: %r" % ticket_id)
        return list(self.on_spec_split(ticket_id) or [])

    # -- fleet surface ---------------------------------------------------------

    def fleet_token(self) -> Optional[str]:
        """This factory's issued fleet key: explicit > credential file > env."""
        if self._fleet_token_explicit:
            return self._fleet_token_explicit
        record = load_fleet_credential(self.config.path)
        return record.get("token") or None

    def fleet_scopes(self) -> List[str]:
        scopes = self.config.get("fleetScopes") or []
        if scopes:
            return [str(s) for s in scopes]
        out = list(DEFAULT_SCOPES)
        cfg = self.fleet_config or {}
        if cfg.get("allow_fleet_queue"):
            out.append(QUEUE_SCOPE)
        return out

    def fleet_allow_queue(self) -> bool:
        if QUEUE_SCOPE in self.fleet_scopes():
            return True
        return bool((self.fleet_config or {}).get("allow_fleet_queue"))

    def descriptor(self, url: Optional[str] = None) -> Dict[str, Any]:
        from . import __version__ as _version
        effective_url = url or self.url
        if self._fleet_descriptor_provider is not None:
            try:
                info = dict(self._fleet_descriptor_provider(effective_url))
            except TypeError:
                info = dict(self._fleet_descriptor_provider())
        else:
            config = self.fleet_config or normalise_fleet_config({}, self.display_name())
            paused = False
            if self.is_paused is not None:
                try:
                    paused = bool(self.is_paused())
                except Exception:
                    paused = False
            info = fleet_info(self.board, config, running=self._httpd is not None,
                              paused=paused, url=effective_url, version=_version)
        # The board's configured lanes (custom lists: release lanes, provider
        # shelves) ride the descriptor so the Fleet Manager can show a
        # factory's real lanes, including the empty ones.
        try:
            info["lanes"] = self.config.custom_lists()
        except Exception:
            pass
        return info

    def fleet_events_since(self, since: int = 0, limit: int = 500) -> Dict[str, Any]:
        if self._fleet_events is not None:
            return self._fleet_events.since(since, limit)
        return {"events": [], "seq": 0}

    def start(self, host: str, port: int) -> str:
        server = self
        # Declared review relationships seed this board's lanes before the
        # first column render, so inbound reviews have somewhere to land.
        try:
            self.config.ensure_review_lanes()
        except Exception:
            pass  # lane seeding must never stop the board from serving

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, status: int, body: Any, content_type: str = "text/html; charset=utf-8",
                      headers: Optional[Dict[str, str]] = None) -> None:
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _redirect(self, location: str, headers: Optional[Dict[str, str]] = None) -> None:
                merged = {"Location": location}
                merged.update(headers or {})
                self._send(302, "", headers=merged)

            def _bearer_claims(self):
                auth = self.headers.get("Authorization") or ""
                if not auth.lower().startswith("bearer "):
                    return None
                return server.oidc_claims(auth[7:].strip())

            def _authed(self) -> bool:
                if server.oidc and self._bearer_claims() is not None:
                    return True
                if not server.password and not server.users and not server.oidc:
                    return True
                jar = cookies.SimpleCookie()
                try:
                    jar.load(self.headers.get("Cookie") or "")
                except cookies.CookieError:
                    return False
                token = jar["board_session"].value if "board_session" in jar else ""
                with server._lock:
                    return token in server._sessions

            def _session_role(self) -> str:
                claims = self._bearer_claims()
                if claims is not None:
                    from circuitflow.oidc import role_from_claims

                    return role_from_claims(
                        claims, str(server.oidc.get("role_claim") or "role"))
                jar = cookies.SimpleCookie()
                try:
                    jar.load(self.headers.get("Cookie") or "")
                except cookies.CookieError:
                    return "operator"
                token = jar["board_session"].value if "board_session" in jar else ""
                with server._lock:
                    entry = server._sessions.get(token) or {}
                return str(entry.get("role") or "operator") if isinstance(entry, dict) else "operator"

            def _session_user(self) -> str:
                """The logged-in username — the audit trail's human rows."""
                claims = self._bearer_claims()
                if claims is not None:
                    for key in ("preferred_username", "email", "sub"):
                        value = str(claims.get(key) or "")
                        if value:
                            return value
                    return ""
                jar = cookies.SimpleCookie()
                try:
                    jar.load(self.headers.get("Cookie") or "")
                except cookies.CookieError:
                    return ""
                token = jar["board_session"].value if "board_session" in jar else ""
                with server._lock:
                    entry = server._sessions.get(token) or {}
                return str(entry.get("user") or "") if isinstance(entry, dict) else ""

            def _require_auth(self) -> bool:
                if self._authed():
                    return True
                self._redirect("/login")
                return False

            def _form(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
                if (self.headers.get("Content-Type") or "").startswith("application/json"):
                    try:
                        parsed = json.loads(raw or "{}")
                        return parsed if isinstance(parsed, dict) else {}
                    except ValueError:
                        return {}
                return {k: v[0] for k, v in parse_qs(raw).items()}

            # -- fleet machine surface ------------------------------------------
            # The factory's issued key authenticates the Fleet Manager in
            # both directions (the same key the factory presents upward).
            # Human board sessions keep their operator/viewer roles.
            def _fleet_presented_token(self) -> str:
                header = self.headers.get("X-CircuitFlow-Token") or ""
                if header:
                    return header.strip()
                auth = self.headers.get("Authorization") or ""
                return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

            def _fleet_actor(self) -> Optional[str]:
                expected = server.fleet_token()
                presented = self._fleet_presented_token()
                if expected and presented and hmac.compare_digest(presented, expected):
                    return "fleet"
                if self._authed():
                    return self._session_role()
                if not server.password and not server.users and not server.oidc and not expected:
                    return "open"
                return None

            def _fleet_send_json(self, status: int, obj: Any) -> None:
                self._send(status, json.dumps(obj), "application/json")

            def _fleet_allowed(self, required_scope: Optional[str] = None, write: bool = False) -> bool:
                actor = self._fleet_actor()
                if actor is None:
                    self._fleet_send_json(401, {"error": "fleet authentication required"})
                    return False
                if actor == "fleet":
                    if required_scope and required_scope not in server.fleet_scopes():
                        # ticket.move into Queued needs the queue scope too.
                        self._fleet_send_json(403, {"error": "factory key lacks scope %s" % required_scope})
                        return False
                    return True
                if write and actor != "operator":
                    self._fleet_send_json(403, {"error": "viewer role is read-only"})
                    return False
                return True

            def _fleet_get(self, path: str, params: Dict[str, Any]) -> bool:
                if path == "/api/fleet/info":
                    if not self._fleet_allowed("tickets:read"):
                        return True
                    self._fleet_send_json(200, server.descriptor())
                    return True
                if path == "/api/fleet/tickets":
                    if not self._fleet_allowed("tickets:read"):
                        return True
                    self._fleet_send_json(200, {"tickets": server.board.list()})
                    return True
                if path.startswith("/api/fleet/tickets/"):
                    if not self._fleet_allowed("tickets:read"):
                        return True
                    ticket = server.board.get(unquote(path[len("/api/fleet/tickets/"):]))
                    if ticket is None:
                        self._fleet_send_json(404, {"error": "ticket not found"})
                    else:
                        self._fleet_send_json(200, ticket)
                    return True
                if path == "/api/fleet/events":
                    if not self._fleet_allowed("tickets:read"):
                        return True
                    try:
                        since = int((params.get("since") or ["0"])[0])
                    except ValueError:
                        since = 0
                    self._fleet_send_json(200, server.fleet_events_since(since))
                    return True
                return False

            def _fleet_post(self, path: str, body: Dict[str, Any]) -> bool:
                if path == "/api/fleet/inbox":
                    if not self._fleet_allowed("inbox:receive", write=True):
                        return True
                    try:
                        with server._lock:
                            result = file_remote_ticket(server.board, body)
                    except ValueError as exc:
                        self._fleet_send_json(400, {"error": str(exc)})
                        return True
                    self._fleet_send_json(200 if result.get("deduped") else 201,
                                          {"ticket_id": result["ticket"]["id"],
                                           "deduped": bool(result.get("deduped")),
                                           "ticket": result["ticket"]})
                    return True
                if path == "/api/fleet/actions":
                    kind = str(body.get("kind") or "")
                    scope = ACTION_SCOPES.get(kind)
                    actor = self._fleet_actor()
                    if actor == "fleet":
                        payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
                        wants_queue = (str(payload.get("to_list") or payload.get("list") or "").lower() == "queued"
                                       or str(payload.get("to_state") or payload.get("state") or "").lower() == "queued")
                        needed = QUEUE_SCOPE if (kind == "ticket.move" and wants_queue) else scope
                        if needed and needed not in server.fleet_scopes():
                            self._fleet_send_json(403, {"error": "factory key lacks scope %s" % needed})
                            return True
                    elif not self._fleet_allowed(scope, write=True):
                        return True
                    if kind == "lane.ensure":
                        payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
                        lane_name = str(payload.get("name") or "").strip()
                        if not lane_name:
                            self._fleet_send_json(400, {"error": "lane.ensure needs a lane name"})
                            return True
                        customs = server.config.custom_lists()
                        if lane_name not in customs:
                            customs.append(lane_name)
                            server.config.save({"customLists": customs})
                        self._fleet_send_json(200, {"status": "applied", "lane": lane_name})
                        return True
                    if kind == "release.trigger" and server._fleet_action_hook is not None:
                        payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
                        result = server._fleet_action_hook(
                            str(payload.get("ticket_id") or body.get("ticket_id") or ""))
                        self._fleet_send_json(200, result)
                        return True
                    action_id = str(body.get("action_id") or "")
                    with server._lock:
                        if action_id and action_id in server._fleet_actions_seen:
                            self._fleet_send_json(200, {"status": "applied", "deduped": True})
                            return True
                        if action_id:
                            server._fleet_actions_seen.add(action_id)
                        result = apply_fleet_action(server.board, body,
                                                    allow_queue=server.fleet_allow_queue())
                    self._fleet_send_json(200, result)
                    return True
                return False

            # -- chrome ---------------------------------------------------------

            def _header(self, params: Dict[str, List[str]]) -> str:
                gear = ("<button type='button' id='gearbtn' class='iconbtn' title='Factory config — main model, project folder' "
                        "aria-label='Factory config'><svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='currentColor' "
                        "stroke-width='2'><circle cx='12' cy='12' r='3'/><path d='M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z'/></svg></button>")
                search = ("<button type='button' id='searchbtn' class='iconbtn' style='margin-left:0' title='Search the board (⌘F / Ctrl+F)' aria-label='Search'>"
                          "<svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2'><circle cx='11' cy='11' r='7'/><path d='m21 21-4.3-4.3'/></svg></button>")
                logout = ('<form method="post" action="/logout" style="display:inline">'
                          '<button class="btn" type="submit">Log out</button></form>') if (server.password or server.users) else ""
                display_mode = server.config.board_display_mode()
                mode_switch = ("<span class='mode-switch' role='group' aria-label='Board display mode'>"
                               "<button type='button' id='mode-kanban' class='mode-btn%s' aria-pressed='%s' title='Kanban — vertical lanes'>▦ Board</button>"
                               "<button type='button' id='mode-list' class='mode-btn%s' aria-pressed='%s' title='List — lanes as folders, tickets indented. Long-press a ticket to drag it.'>☰ List</button></span>"
                               % (" on" if display_mode == "kanban" else "", "true" if display_mode == "kanban" else "false",
                                  " on" if display_mode == "list" else "", "true" if display_mode == "list" else "false"))
                theme_btn = ("<button type='button' id='themebtn' class='iconbtn' style='margin-left:0' "
                             "title='Theme: dark — click for light' aria-label='Theme'>"
                             "<svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='currentColor' "
                             "stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>"
                             "<path d='M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z'/></svg></button>")
                return "".join([
                    "<header>",
                    "<a class='brand' href='/' title='%s board'><img src='/logo.png' width='22' height='22' alt='CircuitFlow logo'>"
                    "<span class='wordmark'>%s</span></a>" % (_esc(server.display_name()), _esc(server.display_name())),
                    "<button type='button' id='newticket' class='btn-blue'>+ New ticket</button>",
                    "<form id='composer' method='post' action='/tickets'>",
                    "<button type='button' id='iconpick' class='btn' title='Choose an icon'>✎</button>",
                    "<input type='hidden' id='cicon' name='icon' value='✎'>",
                    "<span class='hidden-card' id='cwhere'>Queued</span><textarea id='ctitle' name='title' rows='1' placeholder='What needs doing? ⏎ short = title · long = description (name it after) · Queued · Esc closes'></textarea>",
                    "<input type='hidden' id='ctarget' name='target' value='queued'>",
                    "<input type='hidden' id='cnotesval' name='notes' value=''>",
                    "<button class='btn-blue' type='submit' id='cadd'>Add</button>",
                    "<button class='btn' type='button' id='cback' title='Back to the single line (keeps the description)' style='display:none'>‹</button>",
                    "<button class='btn' type='button' id='ccancel'>✕</button>",
                    "<div id='cform2' style='display:none;flex-basis:100%;flex-direction:column;gap:.4rem'>"
                    "<input id='ftitle' placeholder='Name this ticket…' style='width:100%;background:rgba(39,39,42,.6);border:1px solid rgba(144,170,228,.6);border-radius:6px;color:#f4f4f5;padding:.45rem .6rem;font-size:13px;font-weight:500;outline:none'>"
                    "<textarea id='fnotes' rows='4' placeholder='Description…' style='width:100%'></textarea></div></form>",
                    (("<form method='post' action='/plant/play'><button class='btn btn-run' type='submit' title='Run factory — the executor walks the plant; claims a spec, then jobs from Queued'>▶ Run</button></form>")
                     if (server.is_paused and server.is_paused()) else
                     ("<form method='post' action='/plant/pause'><button class='btn btn-stop' type='submit' title='Stop the factory — the board stays up'>■ Stop</button></form>")),
                    "<button class='btn' type='button' id='addlist' title='New list (joins the shelf, left of Triage)'>+ List</button>",
                    mode_switch,
                    "<span style='margin-left:auto;display:flex;gap:.25rem;align-items:center'>" + logout + theme_btn + gear + search + "</span>",
                    "</header>",
                    "<div id='searchbar'><input id='q' placeholder='Search tickets…' style='flex:1;background:#27272a;border:1px solid #3f3f46;border-radius:6px;color:#f4f4f5;padding:.4rem .6rem'></div>",
                ])

            def _page(self, title: str, body: str, js: str = "") -> str:
                collapsed = json.dumps(server.config.collapsed())
                # No meta-refresh: it reloaded the page mid-typing and ate
                # composer text. The script polls instead, and only when idle.
                # The viewport meta is what makes the phone layout reachable at
                # all: without it a real phone lays out at ~980px and the
                # max-width:600px rules below never fire (owner, 2026-12-13:
                # "didn't see responsive layout" on the actual device).
                # The pre-paint script puts the `light` class on before CSS
                # paints (two states: dark / light), so a light board never
                # flashes dark on load.
                return ("<!doctype html><html data-theme='%s'><head><meta charset='utf-8'>"
                        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                        "<script>(function(){if(document.documentElement.dataset.theme==='light')"
                        "document.documentElement.classList.add('light');})();</script>"
                        "<title>%s</title><style>%s</style></head><body>%s"
                        "<script>const COLLAPSED=%s;const STATIONS=%s;const DISPLAY_MODE_EXPLICIT=%s;</script>%s</body></html>"
                        % (_esc(server.config.board_theme()), _esc(title), _CSS, body, collapsed, json.dumps(server.station_names),
                           "true" if server.config.board_display_mode_explicit() else "false",
                           ("<script>%s</script>" % js) if js else ""))

            # -- board ---------------------------------------------------------

            def _board_page(self, params: Dict[str, List[str]]) -> None:
                server.config.reload()
                tickets = server.board.list()
                by_id = {t["id"]: t for t in tickets}
                collapsed = set(server.config.collapsed())
                widths = server.config.lane_widths()
                failures = recent_failures()
                banner = ""
                if failures:
                    latest = failures[-1]
                    banner = ("<div class='search-error' role='alert'>Web search is having trouble: %s — %s "
                              "(%d recent failure%s). For production reliability configure a keyed "
                              "search provider — see the Web search section of the Models docs.</div>"
                              % (_esc(latest["provider"]), _esc(latest["error"][:160]),
                                 len(failures), "s" if len(failures) != 1 else ""))
                display_mode = server.config.board_display_mode()
                target_key = server.config.get("targetColumn") or "queued"
                parts = [self._header(params), banner,
                         "<main><div id='board'%s>" % (" class='list-mode'" if display_mode == "list" else "")]
                for col in server._columns():
                    key = col["key"]
                    if key in collapsed:
                        attention = key in ("review", "triage") and col["items"]
                        count = len(col["items"]) + len(col.get("releases") or [])
                        if display_mode == "list":
                            # List mode collapsed = a header-only folder row:
                            # the same tap contract as an expanded lane (tap
                            # to select, tap again to expand) and a drop
                            # target that appends — no shelf strip.
                            owner_cls = " owner-%s" % col["owner"] if col.get("owner") else ""
                            if key == target_key:
                                owner_cls += " target"
                            rename_kind = "lane" if key in ("in-flight", "review", "done") else "list"
                            parts.append(
                                f"<section class='col collapsed-hdr{owner_cls}' data-state='{_esc(key)}'>"
                                f"<h2 data-rename='{rename_kind}' data-key='{_esc(key)}' data-label='{_esc(col['name'])}' "
                                f"data-current='{_esc(col['name'])}' title='Drag tickets here to append · tap to select · tap again to expand'>"
                                f"<button type='button' class='collapse-btn' data-key='{_esc(key)}' title='Expand column'>›</button>"
                                f"<span class='lane-name' style='color:{col['tint']}'>{_esc(col['name'])}</span>"
                                f"<span class='count'>{count}</span></h2></section>")
                        else:
                            parts.append(
                                "<div class='shelf%s' data-state='%s' title='%s — tap to select, tap again to expand'>%s"
                                "<span class='vname'>%s</span><span class='cnt'>%d</span></div>"
                                % (" target" if key == target_key else "", _esc(key), _esc(col["name"]),
                                   "<span class='attn'></span>" if attention else "",
                                   _esc(col["name"]), count))
                        continue
                    owner_cls = " owner-%s" % col["owner"] if col.get("owner") else ""
                    if key == (server.config.get("targetColumn") or "queued"):
                        owner_cls += " target"
                    width_style = ("width:%dpx;flex-basis:%dpx" % (widths[key], widths[key])) if key in widths else ""
                    rename_kind = "lane" if key in ("in-flight", "review", "done") else "list"
                    if col.get("provider") == "github":
                        glyph_html = ("<svg width='14' height='14' viewBox='0 0 24 24' fill='#a1a1aa' aria-hidden='true'>"
                                      "<path d='M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12'/></svg>")
                    elif col.get("provider") == "jira":
                        glyph_html = "<img src='/jira.png' width='14' height='14' alt='Jira'>"
                    elif key == "triage":
                        glyph_html = ("<svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='#90AAE4' stroke-width='2'>"
                                      "<path d='M22 12h-6l-2 3h-4l-2-3H2'/><path d='M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z'/></svg>")
                    elif col.get("glyph"):
                        glyph_html = "<span style='color:%s;font-size:14px;line-height:1;display:inline-flex'>%s</span>" % (col["tint"], _esc(col["glyph"]))
                    else:
                        glyph_html = ""
                    if key == "triage":
                        extra_html = ("<span class='lane-extra'>"
                                      "<svg width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='#71717a' stroke-width='2'><path d='M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z'/></svg>"
                                      "<svg width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='#71717a' stroke-width='2'><rect x='2' y='4' width='20' height='16' rx='2'/><path d='m22 7-8.97 5.7a2 2 0 0 1-2.06 0L2 7'/></svg>"
                                      "<svg width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='#71717a' stroke-width='2'><path d='M2 20h20M4 20V10l5 4V10l5 4V4h4v16'/></svg>"
                                      "<svg width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='#E5A880' stroke-width='2'><circle cx='12' cy='8' r='4'/><path d='M4 21c0-4 3.6-6 8-6s8 2 8 6'/></svg>"
                                      "</span>")
                    else:
                        extra_html = ("<span class='lane-extra'>%s</span>" % _esc(col["extra"])) if col.get("extra") else ""
                    count = len(col["items"]) + len(col.get("releases") or [])
                    parts.append(
                        f"<section class='col{owner_cls}' data-state='{_esc(key)}' style='{width_style}'>"
                        f"<h2 data-rename='{rename_kind}' data-key='{_esc(key)}' data-label='{_esc(col['name'])}' "
                        f"data-current='{_esc(col['name'])}' title='Drag to rearrange · double-click to rename'>"
                        f"<button type='button' class='collapse-btn' data-key='{_esc(key)}' title='Collapse column'>‹</button>"
                        f"{glyph_html}<span class='lane-name' style='color:{col['tint']}'>{_esc(col['name'])}</span>{extra_html}"
                        f"<span class='count'>{count}</span></h2><div class='cards'>")
                    for ticket in col["items"]:
                        parts.append(self._card(ticket, by_id))
                    for release in col.get("releases") or []:
                        parts.append("<div class='card'><span class='ttl'>🚀 %s</span>"
                                     "<div class='meta'>%s</div></div>"
                                     % (_esc(release["label"]), _esc(", ".join(release["tickets"]))))
                    if not col["items"] and not col.get("releases"):
                        empty_text = "Nothing here yet" if col.get("system", True) else "Drop tickets here"
                        parts.append("<div class='empty'>%s</div>" % empty_text)
                    parts.append("</div>")
                    parts.append("<div class='lane-addwrap'><button type='button' class='lane-add' title='Add a ticket to %s'>+</button></div>"
                                 % _esc(col["name"]))
                    parts.append("<div class='resize' title='Drag to resize'></div></section>")
                parts.append("</div>")
                selected = (params.get("selected") or [None])[0]
                if selected and selected in by_id:
                    parts.append(self._preview(by_id[selected], by_id, params))
                parts.append("</main>")
                if server.config.show_token_usage():
                    usage = server.config.token_usage()
                    parts.append("<div id='tokenFooter' title='Tokens in / out: %s / %s'>%s</div>"
                                 % (_esc("{:,}".format(usage["input"])), _esc("{:,}".format(usage["output"])),
                                    _esc(format_token_usage(usage))))
                parts.append(self._config_panel(params))
                if params.get("saved"):
                    parts.append("<div class='badge' style='position:fixed;left:1rem;bottom:1rem'>Saved</div>")
                self._send(200, self._page(server.display_name(), "".join(parts), _JS))

            def _card(self, ticket: Dict[str, Any], by_id: Dict[str, Any]) -> str:
                tid = quote(str(ticket["id"]))
                state = ticket.get("state", "queued")
                glyph = ("<span class='spinner'></span>" if state == "in-flight"
                         else "<span style='color:#a1a1aa'>%s</span>" % _esc(ticket.get("icon") or "✎"))
                prio = ""
                if ticket.get("priority") in (1, 2, 3):
                    color = {1: "#E36558", 2: "#E5A880", 3: "#90AAE4"}[ticket["priority"]]
                    prio = "<span class='prio' style='color:%s'>P%d</span>" % (color, ticket["priority"])
                trail = ticket.get("trail") or []
                rcount = "<span class='rcount' title='%d trail entries'>%d</span>" % (len(trail), len(trail)) if trail else ""
                bits = [("<div class='card' draggable='true' data-id='%s' data-state='%s' data-kind='%s'><div class='topline'>"
                         "<span class='ttl'>%s<span class='ttl-link' data-id='%s'>%s</span></span>%s%s</div>"
                         % (_esc(ticket["id"]), _esc(state), _esc(ticket.get("kind") or "ticket"), glyph, _esc(ticket["id"]),
                            _esc(ticket.get("title", "")) or "<span style='font-style:italic;color:#71717a'>unnamed — name it in the preview</span>", prio, rcount))]
                issue = ticket.get("issue") if isinstance(ticket.get("issue"), dict) else None
                if issue:
                    bits.append("<div class='row2'>%s</div>" % self._issue_row(issue))
                marks = []
                derived = _derived_from(ticket, by_id)
                if derived:
                    marks.append("<span title='Provenance — a spec dep is a reference, not a gate'>%s</span>" % _esc(derived))
                waiting = _waiting_on(ticket, by_id)
                if waiting:
                    marks.append("<span class='wait' title='The claim gate holds this ticket until the row is done'>%s</span>" % _esc(waiting))
                conn = ticket.get("connection_issue") if isinstance(ticket.get("connection_issue"), dict) else None
                if conn:
                    marks.append("<span class='wait' title='Connection broken — %s. The factory is holding this ticket and retrying; it is NOT lost.'>🔌 connection</span>"
                                 % _esc(conn.get("reason", "")))
                if ticket.get("lane") is not None:
                    marks.append("<span>lane %s</span>" % _esc(ticket["lane"]))
                labels = ticket.get("labels") or []
                for label in labels[:3]:
                    marks.append("<span class='chip'>%s</span>" % _esc(label))
                if ticket.get("kind") == "spec":
                    marks.append("<span class='chip spec'>spec</span>")
                    lands = str(ticket.get("lands_as") or ticket.get("landsAs") or "")
                    if lands in ("shared", "branch", "experimental"):
                        marks.append("<span class='chip lands' title='Lands as: %s — %s'>%s</span>" % (
                            _esc(lands),
                            _esc({"shared": "builds in the main checkout, ships with the plant",
                                  "branch": "own feature branch, merges alone when done",
                                  "experimental": "isolated spike, never merges until promoted"}[lands]),
                            _esc(lands)))
                bits.append("<div class='row2'>%s</div>" % "".join(marks))
                if self._column_for_static(ticket) == "review" or state == "review":
                    bits.append("<div class='reviews'><form method='post' action='/gate/%s/approve'><button class='approve'>Approve</button></form>"
                                "<form method='post' action='/gate/%s/reject'><button class='reject'>Triage</button></form></div>" % (tid, tid))
                bits.append("</div>")
                return "".join(bits)

            @staticmethod
            def _column_for_static(ticket: Dict[str, Any]) -> str:
                return str(ticket.get("state", ""))

            def _issue_row(self, issue: Dict[str, Any]) -> str:
                bits = []
                if issue.get("provider") == "jira":
                    bits.append("<img src='/jira.png' width='14' height='14' alt='Jira'>")
                else:
                    bits.append("<span style='color:#a1a1aa'>🐙</span>")
                if issue.get("number") is not None:
                    bits.append("#%s" % _esc(issue["number"]))
                if issue.get("type"):
                    bits.append("<span class='chip'>%s</span>" % _esc(issue["type"]))
                if issue.get("assignees"):
                    bits.append("<span class='chip' style='background:rgba(229,168,128,.15);color:#E5A880'>assigned: %s</span>"
                                % _esc(issue["assignees"][0]))
                for color in (issue.get("labelColors") or [])[:3]:
                    bits.append("<span class='dot' style='background:#%s'></span>" % _esc(color))
                return "".join(bits)

            def _preview(self, ticket: Dict[str, Any], by_id: Dict[str, Any], params: Dict[str, List[str]]) -> str:
                # A direct port of Circuitry's PreviewPanel: tab bar
                # (Details/Report/Trace + factory log + layout + close),
                # editable title/notes, priority + lane selects, dependency
                # and spec boxes, report rows with a comment form.
                tid = quote(str(ticket["id"]))
                trail = [e for e in ticket.get("trail") or [] if isinstance(e, dict)]
                station_rows = [e for e in trail if e.get("station") or e.get("kind") == "note" or e.get("event") == "note"]
                wanted = (params.get("tab") or [None])[0]
                tab = wanted if wanted in ("details", "report", "trace", "log") else (
                    "report" if station_rows else "details")

                def tablink(key: str, label: str, badge: str = "") -> str:
                    cls = "pv-tab on" if tab == key else "pv-tab"
                    return ("<a class='%s' href='/?selected=%s&tab=%s'>%s%s</a>"
                            % (cls, tid, key, _esc(label), badge))

                report_badge = ("<span class='pv-count'>%d</span>" % len(station_rows)) if station_rows else ""
                trace_badge = ("<span class='pv-tcount'>%d</span>" % len(trail)) if trail else ""
                head = ("<div class='pv-head'>" + tablink("details", "Details")
                        + tablink("report", "Report", report_badge)
                        + tablink("trace", "Trace", trace_badge)
                        + "<span style='margin-left:auto;display:flex;gap:.25rem;align-items:center'>"
                        + ("<a class='pv-icon%s' href='/?selected=%s&tab=log' title='Factory log'>≣</a>"
                           % (" on" if tab == "log" else "", tid))
                        + "<button type='button' class='pv-icon' id='pvlayout' title='Toggle preview layout'>▦</button>"
                        + "<a class='pv-icon' href='/' title='Close'>✕</a></span></div>")

                if tab == "log":
                    rows = []
                    for report in reversed(server.board.reports()):
                        rows.append("<div class='pv-logrow'><b>%s</b> %s</div>"
                                    % (_esc(report.get("pass_id") or report.get("label") or "pass"),
                                       _esc(json.dumps(report.get("tickets") or {}, default=str))))
                    for other in server.board.list():
                        for entry in reversed(other.get("trail") or []):
                            rows.append("<div class='pv-logrow'><span class='meta'>%s</span> %s</div>"
                                        % (_esc(other["id"]), _esc(_trail_line(entry))))
                    return "<aside id='preview'>%s<div class='pv-body'>%s</div></aside>" % (
                        head, "".join(rows) or "<div class='pv-empty'>No factory activity yet.</div>")

                if tab == "trace":
                    rows = "".join(
                        "<div class='pv-row'><div class='pv-rowhead'><span class='pv-badge' style='background:#3f3f46'>%s</span>"
                        "%s<span class='pv-when'>%s</span></div><details><summary>snapshot</summary><pre>%s</pre></details></div>"
                        % (_esc(e.get("station") or e.get("event") or "entry"),
                           _esc(e.get("exit") or ""), _esc(_when(e)), _esc(json.dumps(e, indent=1, default=str)))
                        for e in trail)
                    return ("<aside id='preview'>%s<div class='pv-body'>%s</div></aside>"
                            % (head, rows or "<div class='pv-empty'>No trace yet — this ticket hasn't been walked.</div>"))

                if tab == "report":
                    rows = []
                    for entry in station_rows:
                        text = str(entry.get("text") or entry.get("summary") or entry.get("findings")
                                   or entry.get("reason") or "")
                        full = "\n".join("%s: %s" % (k, entry[k]) for k in ("summary", "findings", "reason", "text") if entry.get(k))
                        color = _STATION_COLORS.get(str(entry.get("station")), "#52525b")
                        long_text = "\n\n" in text or len(text) > 200
                        body = "<div class='pv-text'>%s</div>" % _esc(text.split("\n\n")[0])
                        if long_text:
                            body += "<details><summary class='pv-more'>show full report</summary><div class='pv-text'>%s</div></details>" % _esc(full)
                        rows.append(
                            "<div class='pv-row'><div class='pv-rowhead'><span class='pv-badge' style='background:%s'>%s</span>"
                            "<span class='pv-when'>%s</span></div>%s</div>"
                            % (color, _esc(entry.get("station") or "note"), _esc(_when(entry)), body))
                    comment = ("<form method='post' action='/tickets/%s/comment' class='pv-comment'>"
                               "<input name='text' placeholder='Add a note for the next pass…' autocomplete='off'>"
                               "<button class='btn-blue' type='submit'>Post</button></form>" % tid)
                    body = ("<div class='pv-body-col'>%s%s</div>"
                            % ("".join(rows) or "<div class='pv-empty'>No reports yet — this ticket hasn't been walked.</div>", comment))
                    return "<aside id='preview'>%s%s</aside>" % (head, body)

                # Details -----------------------------------------------------
                current_col = server._column_for(ticket, server.config.connected_lanes())
                move_options = "".join(
                    "<option value='%s'%s>%s</option>" % (_esc(c["key"]), " selected" if c["key"] == current_col else "", _esc(c["name"]))
                    for c in server._columns() if c["key"] != "shipped")
                priority_options = "".join(
                    "<option value='%d'%s>%s</option>" % (n, " selected" if ticket.get("priority", 0) == n else "", label)
                    for n, label in ((0, "no priority"), (1, "P1 — urgent"), (2, "P2 — high"), (3, "P3 — normal")))
                # LANDS-AS (specs only): the spec's selector — shared with
                # the plant, own branch, or experimental (never auto-merges).
                lands_options = "".join(
                    "<option value='%s'%s>%s</option>" % (v, " selected" if (ticket.get("lands_as") or ticket.get("landsAs") or "shared") == v else "", label)
                    for v, label in (("shared", "Shared"), ("branch", "Branch"), ("experimental", "Experimental")))
                notes_view = "".join(
                    "<div class='pv-notesec'>%s%s</div>"
                    % (("<div class='pv-notesec-label'>%s</div>" % _esc(label)) if label else "",
                       "".join("<div class='pv-noteline'><span class='pv-bullet'>•</span><span>%s</span></div>" % _esc(line[2:])
                               if line.lstrip().startswith("- ") else
                               "<div class='pv-noteline'>%s</div>" % (_esc(line) or "&nbsp;")
                               for line in lines))
                    for label, lines in _parse_notes(str(ticket.get("notes") or "")))
                deps = ticket.get("depends_on") or ticket.get("dependsOn") or []
                dep_box = ""
                if deps:
                    dep_rows = []
                    for dep_id in deps:
                        dep = by_id.get(dep_id)
                        satisfied = dep is not None and (dep.get("kind") == "spec" or dep.get("state") in ("done", "review"))
                        dep_rows.append(
                            "<div class='pv-deprow'><span style='color:%s'>%s</span><span class='pv-deptitle'>%s</span>"
                            "<span style='margin-left:auto;font-size:10px;color:%s'>%s</span></div>"
                            % ("#98BE84" if satisfied else "#71717a", "✓" if satisfied else "◷",
                               _esc((dep or {}).get("title") or dep_id), "#98BE84" if satisfied else "#71717a",
                               "done" if satisfied else "waiting"))
                    dep_box = ("<div class='pv-box'><div class='pv-boxhead'>◷ Waiting on</div>%s</div>" % "".join(dep_rows))
                spec_box = ""
                if ticket.get("kind") == "spec":
                    children = [t for t in by_id.values()
                                if (t.get("parent_id") or t.get("parentId") or t.get("parent")) == ticket["id"]]
                    child_rows = "".join(
                        "<div class='pv-deprow'><span>%s</span><span class='pv-deptitle'>%s</span>%s</div>"
                        % (_esc(t.get("icon") or "✎"), _esc(t.get("title") or "unnamed"),
                           "" if t.get("state") == "done" else "<span class='meta'>· open</span>")
                        for t in children)
                    spec_box = ("<div class='pv-box'><div class='pv-boxhead' style='color:#AA7B54'>▦ Spec"
                                "<span style='font-weight:400;color:#a1a1aa'> · %s</span></div>%s</div>"
                                % (_esc("%d jobs filed" % len(children) if children else "draft — approval files the split into Queued"),
                                   child_rows))
                lands_form = ""
                if ticket.get("kind") == "spec":
                    lands_form = ("<form method='post' action='/tickets/%s/update'>"
                                  "<select name='lands_as' title='Lands as — Shared: builds in the main checkout and ships with the plant. "
                                  "Branch: own feature branch, merges alone when done. Experimental: isolated spike, never merges until promoted.' "
                                  "onchange='this.form.submit()'>%s</select></form>" % (tid, lands_options))
                autofocus = "" if ticket.get("title") else " autofocus"
                return "".join([
                    "<aside id='preview'>", head, "<div class='pv-body'>",
                    "<form method='post' action='/tickets/%s/update' class='pv-titlerow'>" % tid,
                    "<span class='pv-glyph'>%s</span><input name='title' value='%s' placeholder='Name this ticket…'%s></form>"
                    % (_esc(ticket.get("icon") or "✎"), _esc(ticket.get("title") or ""), autofocus),
                    "<div class='pv-selectrow'>",
                    "<form method='post' action='/tickets/%s/update'><select name='priority' onchange='this.form.submit()'>%s</select></form>"
                    % (tid, priority_options),
                    lands_form,
                    "<form method='post' action='/move'><input type='hidden' name='id' value='%s'>"
                    "<select name='to' onchange='this.form.submit()'>%s</select></form>"
                    % (_esc(ticket["id"]), move_options),
                    "</div>",
                    "<div class='pv-noteshead'><span>Notes</span><button type='button' id='noteseditbtn'>Edit</button></div>",
                    "<div class='pv-notesview' id='notesView'>%s</div>" % (notes_view or "<span class='meta'>No notes yet.</span>"),
                    "<form method='post' action='/tickets/%s/update' id='notesEdit' style='display:none'>"
                    "<textarea name='notes' rows='6' placeholder='Notes, acceptance criteria, context…'>%s</textarea>"
                    "<div style='margin-top:.4rem'><button class='btn-blue' type='submit'>Save notes</button></div></form>"
                    % (tid, _esc(ticket.get("notes") or "")),
                    dep_box, spec_box,
                    "</div></aside>",
                ])

            # -- config slide-out --------------------------------------------

            def _config_panel(self, params: Dict[str, List[str]]) -> str:
                cfg = server.config.reload()
                integrations = cfg.get("integrations") or {}
                github = integrations.get("github") or {}
                jira = integrations.get("jira") or {}
                names = cfg.get("laneNames") or {}

                def text(key, label, value="", kind="text", hint="", placeholder=""):
                    return ("<div><h2>%s</h2><input type='%s' name='%s' value='%s' placeholder='%s' title='%s'>"
                            "%s</div>" % (_esc(label), kind, key, _esc(value), _esc(placeholder),
                                         _esc(hint), ("<div class='hint'>%s</div>" % _esc(hint)) if hint else ""))
                def area(key, label, value=""):
                    return ("<div><h2>%s</h2><textarea name='%s'>%s</textarea></div>"
                            % (_esc(label), key, _esc(value)))
                def check(key, label, checked, hint=""):
                    return ("<label class='check'><input type='checkbox' name='%s' value='1'%s><span>%s</span></label>"
                            % (key, " checked" if checked else "", _esc(label)))
                def select(key, label, options, value):
                    opts = "".join("<option value='%s'%s>%s</option>" % (_esc(v), " selected" if v == value else "", _esc(v))
                                   for v in options)
                    return "<div><h2>%s</h2><select name='%s'>%s</select></div>" % (_esc(label), key, opts)

                # Per-picker CLI model/effort controls (owner, 2026-12-13 —
                # parity with Circuitry's factory config panel): pick a CLI
                # and its OWN probed model list appears (searchable), with
                # its effort levels; a hosted/local model gets the effort
                # selector only. Writes modelOptions.<picker> = {cli, model,
                # effort} into config.json; the plant resolves it.
                _all_opts = cfg.get("modelOptions") or {}
                _clis = ["claude-code", "opencode", "codex", "gemini", "antigravity", "qwen", "dsh"]

                def cli_controls(picker, model_input):
                    opts = _all_opts.get(picker) if isinstance(_all_opts, dict) else None
                    opts = opts if isinstance(opts, dict) else {}
                    sel_cli = str(opts.get("cli") or "")
                    effort_now = str(opts.get("effort") or "")
                    cli_options = "".join(
                        "<option value='%s'%s>%s</option>" % (_esc(c), " selected" if c == sel_cli else "", _esc(c))
                        for c in _clis)
                    hosted_options = "".join(
                        "<option value='%s'%s>Effort: %s</option>" % (_esc(v), " selected" if v == effort_now else "", _esc(v or "auto"))
                        for v in ["", "minimal", "low", "medium", "high"])
                    return (
                        "<details class='cliopts' data-picker='%s' data-modelinput='%s' style='margin:-4px 0 8px'%s>"
                        "<summary style='cursor:pointer;color:#a1a1aa' title='CLI model + effort for this picker (defaults to the CLI’s own last-used model)'>⚙ Model options</summary>"
                        "<select name='cli-%s' class='cli-select' title='Run this picker on a CLI coding harness: its own model list and effort levels, probed from the CLI'>"
                        "<option value=''>No CLI — hosted/local model</option>%s</select>"
                        "<div class='cli-detail' hidden>"
                        "<input type='search' class='cli-search' placeholder='Search CLI models…' style='margin-top:4px'>"
                        "<div class='cli-list' style='height:140px;min-height:48px;max-height:320px;resize:vertical;overflow:auto;border:1px solid #3f3f46;border-radius:6px;margin-top:4px' title='Drag the corner to resize the model list'></div>"
                        "<input type='hidden' name='cliModel-%s' value='%s'>"
                        "<select name='cliEffort-%s' class='cli-effort' data-current='%s' style='margin-top:4px'></select>"
                        "</div>"
                        "<select name='effort-%s' class='hosted-effort' title='Reasoning effort for a hosted/local model'>%s</select>"
                        "</details>"
                        % (_esc(picker), _esc(model_input), " open" if opts else "", _esc(picker), cli_options,
                           _esc(picker), _esc(str(opts.get("model") or "")), _esc(picker),
                           _esc(effort_now), _esc(picker), hosted_options))

                return "".join([
                    "<aside id='configPanel'><div class='chead'><b>Factory config</b>",
                    "<button type='button' id='configclose' class='iconbtn' style='margin-left:auto' title='Close factory config'>✕</button></div>",
                    "<form method='post' action='/config' style='display:contents'>",
                    "<div class='cbody'>",
                    "<div><h2>Project folder</h2><div style='color:#d4d4d8'>📁 %s</div></div>"
                    % _esc(server.project_label or "(embedded board)"),
                    text("boardName", "Board name", cfg.get("boardName") or "", hint="The wordmark text beside the logo", placeholder="CircuitFlow"),
                    text("username", "Username", cfg.get("username") or "", hint="Login name for the served board (with the password)", placeholder="operator"),
                    "<div><h2>Deploy servers</h2><div class='hint'>Standalone plant — the project folder above is where this server works.</div></div>",
                    ("<div><h2>Fleet Manager</h2>"
                     + (("<div class='hint'>Connected as <b>%s</b> to %s (key %s).</div>"
                         "<button type='button' class='btn-blue' id='fleetDisconnect'>Disconnect</button>"
                         % (_esc(cfg.get("fleetFactoryRef") or ""), _esc(cfg.get("fleetManagerUrl") or ""),
                            _esc(cfg.get("fleetKeyId") or "")))
                        if cfg.get("fleetFactoryRef") else
                        ("<div><label>Fleet Manager URL</label><input name='fleetManagerUrl' id='fleetManagerUrl' placeholder='https://fleet.example.com:8100' style='width:100%'></div>"
                         "<div><label>Factory key (issued by the Fleet Manager)</label><input name='fleetKey' id='fleetKey' type='password' autocomplete='off' style='width:100%'></div>"
                         "<button type='button' class='btn-blue' id='fleetConnect'>Connect</button>"))
                     + "</div>"),
                    text("model", "Main model", cfg.get("model") or "", hint="The model every station runs on unless a station overrides it", placeholder="default"),
                    cli_controls("main", "model"),
                    text("utilityModel", "Utility model", cfg.get("utilityModel") or "", hint="None = factory main model", placeholder="None (use factory model)"),
                    cli_controls("utility", "utilityModel"),
                    text("fallbackModel", "Fallback model", cfg.get("fallbackModel") or "", hint="One retry when the main model is down", placeholder="None"),
                    cli_controls("fallback", "fallbackModel"),
                    text("maxSteps", "Max steps", cfg.get("maxSteps") or "", kind="number", hint="Step cap per station run", placeholder="60 (app default)"),
                    text("maxDuration", "Max duration (min)", cfg.get("maxDuration") or "", kind="number", hint="Wall-clock cap per station run", placeholder="60 (factory default)"),
                    text("loopbackRetries", "Loop-back retries", cfg.get("loopbackRetries") or "", kind="number", hint="Default attempts before a looped-back ticket files to Triage", placeholder="3 (default)"),
                    check("maximizeThroughput", "Maximize throughput", cfg.get("maximizeThroughput", True) is not False),
                    area("houseRules", "House rules", cfg.get("houseRules", "")),
                    area("localTestStrategy", "Local test strategy", cfg.get("localTestStrategy", "")),
                    area("cloudTestStrategy", "Cloud test strategy", cfg.get("cloudTestStrategy", "")),
                    select("environment", "Environment", ["local", "cloud"], cfg.get("environment", "local")),
                    select("worktreeScope", "Worktree scope", ["ticket", "spec", "release"], cfg.get("worktreeScope", "ticket")),
                    select("worktreeOnboard", "Worktree onboarding", ["symlink", "cow", "copy", "none"], cfg.get("worktreeOnboard", "symlink")),
                    text("maxWorktrees", "Max worktrees", cfg.get("maxWorktrees") or "", kind="number", hint="Blank = unlimited", placeholder="Unlimited"),
                    text("maxThreads", "Max threads", cfg.get("maxThreads") if cfg.get("maxThreads") is not None else 10, kind="number", hint="Default 10; 1 = sequential"),
                    check("stationTrace", "Enable trace", cfg.get("stationTrace", True) is not False),
                    "<div><h2>Lanes</h2>"
                    + "<div class='hint'>Defined lanes are how the pipeline is set up: finished work parks in Review for approval, stuck work files to Triage, and routed tickets and fleet filings land in the lanes named here. System lanes: Specs · Backlog · Triage · Queued · In Progress · Review · Approved · Shipped.</div>"
                    + "".join(
                        "<form method='post' action='/lists' style='display:inline-block;margin:0 .3rem .3rem 0'>"
                        "<input type='hidden' name='remove' value='%s'>"
                        "<button class='btn' type='submit'>%s ✕</button></form>" % (_esc(name), _esc(name))
                        for name in server.config.custom_lists())
                    + "<form method='post' action='/lists' style='display:flex;gap:.4rem;max-width:300px'>"
                    + "<input type='text' name='name' placeholder='New lane name' style='flex:1;background:#27272a;color:#f4f4f5;border:1px solid #3f3f46;border-radius:6px;padding:.4rem .6rem'>"
                    + "<button class='btn-blue' type='submit'>Add lane</button></form></div>",
                    "<div><h2>Display</h2>"
                    + check("showTokenUsage", "Show token usage footer", cfg.get("showTokenUsage") is True)
                    + "<div class='hint'>A small tokens-in/out reading (e.g. 0.05m/1.25m) at the bottom of the board, aligned right.</div></div>",
                    text("laneName-in-flight", "Lane name — In Progress", names.get("in-flight", ""), placeholder="In Progress"),
                    text("laneName-review", "Lane name — Review", names.get("review", ""), placeholder="Review"),
                    text("laneName-done", "Lane name — Approved", names.get("done", ""), placeholder="Approved"),
                    "<div><h2>Issue tracking — GitHub</h2>",
                    check("github-enabled", "GitHub Issues lane connected", bool(github.get("enabled"))),
                    text("github-repo", "Repo override", github.get("repo", ""), hint="owner/name; empty mirrors the bound folder's own remote", placeholder="e.g. acme/public-tickets"),
                    area("github-extraRepos", "Additional repos (one per line)", "\n".join(github.get("extraRepos") or [])),
                    text("github-pollSeconds", "Poll seconds", github.get("pollSeconds") or "", kind="number"),
                    "</div><div><h2>Issue tracking — Jira</h2>",
                    check("jira-enabled", "Jira lane connected", bool(jira.get("enabled"))),
                    text("jira-site", "Site", jira.get("site", ""), hint="e.g. acme.atlassian.net"),
                    text("jira-project", "Project", jira.get("project", "")),
                    text("jira-type", "Issue type", jira.get("type", "")),
                    text("jira-statusMap-claimed", "Status on claimed", (jira.get("statusMap") or {}).get("claimed", "")),
                    text("jira-statusMap-inProgress", "Status on in-progress", (jira.get("statusMap") or {}).get("inProgress", "")),
                    text("jira-watchStatuses", "Watch statuses (comma-separated)", ", ".join(jira.get("watchStatuses") or [])),
                    "<div class='hint'>Credentials come from the environment (JIRA_EMAIL / JIRA_API_TOKEN, gh token) — never stored here.</div>",
                    "<button class='btn-blue' type='submit'>Save config</button>",
                    "</div></form></aside>",
                    "<script>document.querySelectorAll('.cliopts').forEach(function(box){"
                    "var picker=box.dataset.picker, sel=box.querySelector('.cli-select'),"
                    "detail=box.querySelector('.cli-detail'), search=box.querySelector('.cli-search'),"
                    "list=box.querySelector('.cli-list'), hidden=box.querySelector(\"input[name='cliModel-\"+picker+\"']\"),"
                    "effortSel=box.querySelector('.cli-effort'), hosted=box.querySelector('.hosted-effort'), models=[];"
                    "function renderList(){var q=(search.value||'').toLowerCase(); list.innerHTML='';"
                    "[{id:'',label:'(CLI default)'}].concat(models).forEach(function(m){"
                    "if(q && m.id.toLowerCase().indexOf(q)<0) return;"
                    "var row=document.createElement('div'), sp=document.createElement('span');"
                    "sp.textContent=m.label||m.id||'(CLI default)'; row.appendChild(sp); row.title=m.id||'';"
                    "row.style.cssText='padding:3px 8px;cursor:pointer;overflow:hidden;white-space:nowrap;'+(hidden.value===m.id?'background:#2563eb;color:#fff':'');"
                    "sp.style.cssText='display:inline-block;white-space:nowrap;';"
                    "row.onmouseenter=function(){var extra=sp.scrollWidth-(row.clientWidth-16); if(extra>0){sp.style.transition='transform '+Math.max(700,Math.min(4000,extra/40*1000))+'ms linear'; sp.style.transform='translateX(-'+extra+'px)';}};"
                    "row.onmouseleave=function(){sp.style.transition='transform 150ms linear'; sp.style.transform='';};"
                    "row.onclick=function(){hidden.value=m.id; renderList();}; list.appendChild(row);});}"
                    "function load(cli){if(!cli){detail.hidden=true; hosted.style.display=''; return;}"
                    "hosted.style.display='none'; detail.hidden=false;"
                    "fetch('/api/cli-models?cli='+encodeURIComponent(cli)).then(function(r){return r.json();}).then(function(data){"
                    "models=(data.models||[]).map(function(m){return {id:m.id, label:m.id};});"
                    "var efforts=data.efforts||[], cur=effortSel.dataset.current||'';"
                    "if(!efforts.length && cli==='opencode' && effortSel.tagName!=='INPUT'){var inp=document.createElement('input'); inp.type='text'; inp.name=effortSel.name; inp.className='cli-effort'; inp.value=cur; inp.placeholder='Effort / variant (e.g. high, deep)'; inp.title='OpenCode runs effort as a variant of the model (#variant)'; inp.style.cssText='margin-top:4px'; effortSel.replaceWith(inp); effortSel=inp;}"
                    "else if(efforts.length && effortSel.tagName==='INPUT'){var sel2=document.createElement('select'); sel2.name=effortSel.name; sel2.className='cli-effort'; sel2.dataset.current=effortSel.value||cur; sel2.style.cssText='margin-top:4px'; effortSel.replaceWith(sel2); effortSel=sel2;}"
                    "if(effortSel.tagName==='SELECT'){effortSel.innerHTML='<option value=\"\">Effort: auto</option>'+efforts.map(function(e){return '<option value=\"'+e+'\"'+(e===cur?' selected':'')+'>Effort: '+e+'</option>';}).join(''); effortSel.style.display=efforts.length?'':'none';}"
                    "renderList();"
                    "}).catch(function(){models=[]; renderList();});}"
                    "sel.addEventListener('change', function(){load(sel.value);"
                    "var nameInput=document.querySelector(\"input[name='\"+box.dataset.modelinput+\"']\");"
                    "if(nameInput && sel.value) nameInput.value=sel.value;});"
                    "search.addEventListener('input', renderList);"
                    "if(sel.value) load(sel.value);"
                    "});</script>",
                    "<script>(function(){document.getElementById('fleetConnect')?.addEventListener('click',async function(){this.disabled=true;"
                    "var r=await fetch('/api/fleet/connect',{method:'POST',headers:{'Content-Type':'application/json'},"
                    "body:JSON.stringify({manager_url:document.getElementById('fleetManagerUrl')?.value,key:document.getElementById('fleetKey')?.value})});"
                    "if(r.ok)location.reload();else{this.disabled=false;alert('Fleet connection failed: '+(await r.text()));}});"
                    "document.getElementById('fleetDisconnect')?.addEventListener('click',async function(){await fetch('/api/fleet/disconnect',{method:'POST'});location.reload();});})();</script>",
                ])

            def _save_config(self, form: Dict[str, Any]) -> None:
                def num(key):
                    raw = str(form.get(key) or "").strip()
                    return int(raw) if raw.lstrip("-").isdigit() else None
                def lines(key):
                    return [ln.strip() for ln in str(form.get(key) or "").splitlines() if ln.strip()]
                def picker_opts(picker):
                    cli = str(form.get("cli-" + picker) or "").strip()
                    sub = str(form.get("cliModel-" + picker) or "").strip()
                    effort = str(form.get("cliEffort-" + picker) or form.get("effort-" + picker) or "").strip()
                    out = {}
                    if cli:
                        out["cli"] = cli
                    if sub:
                        out["model"] = sub
                    if effort and effort != "off":
                        out["effort"] = effort
                    return out
                model_options = {p: picker_opts(p) for p in ("main", "utility", "fallback")}
                values: Dict[str, Any] = {
                    "boardName": str(form.get("boardName") or "").strip() or None,
                    "username": str(form.get("username") or "").strip() or None,
                    "model": str(form.get("model") or "").strip() or None,
                    "utilityModel": str(form.get("utilityModel") or "").strip() or None,
                    "fallbackModel": str(form.get("fallbackModel") or "").strip() or None,
                    "modelOptions": {k: v for k, v in model_options.items() if v},
                    "maxSteps": num("maxSteps"),
                    "maxDuration": num("maxDuration"),
                    "loopbackRetries": num("loopbackRetries"),
                    "maximizeThroughput": form.get("maximizeThroughput") == "1",
                    "houseRules": form.get("houseRules", ""),
                    "localTestStrategy": form.get("localTestStrategy", ""),
                    "cloudTestStrategy": form.get("cloudTestStrategy", ""),
                    "environment": form.get("environment", "local"),
                    "worktreeScope": form.get("worktreeScope", "ticket"),
                    "worktreeOnboard": form.get("worktreeOnboard", "symlink"),
                    "maxWorktrees": num("maxWorktrees"),
                    "maxThreads": num("maxThreads"),
                    "stationTrace": form.get("stationTrace") == "1",
                    "showTokenUsage": form.get("showTokenUsage") == "1",
                    "laneNames": {k: v for k, v in {
                        "in-flight": str(form.get("laneName-in-flight") or "").strip(),
                        "review": str(form.get("laneName-review") or "").strip(),
                        "done": str(form.get("laneName-done") or "").strip(),
                    }.items() if v},
                    "integrations": {
                        "github": {
                            "enabled": form.get("github-enabled") == "1",
                            "repo": str(form.get("github-repo") or "").strip(),
                            "extraRepos": lines("github-extraRepos"),
                            "pollSeconds": num("github-pollSeconds"),
                        },
                        "jira": {
                            "enabled": form.get("jira-enabled") == "1",
                            "site": str(form.get("jira-site") or "").strip(),
                            "project": str(form.get("jira-project") or "").strip(),
                            "type": str(form.get("jira-type") or "").strip(),
                            "statusMap": {
                                "claimed": str(form.get("jira-statusMap-claimed") or "").strip(),
                                "inProgress": str(form.get("jira-statusMap-inProgress") or "").strip(),
                            },
                            "watchStatuses": [s.strip() for s in str(form.get("jira-watchStatuses") or "").split(",") if s.strip()],
                        },
                    },
                }
                server.config.save(values)
                self._redirect("/?config=1&saved=1")

            # -- verbs -------------------------------------------------------

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path, params = parsed.path, parse_qs(parsed.query)
                if path == "/healthz":
                    self._fleet_send_json(200, {"ok": True})
                    return
                if path.startswith("/api/fleet/") and self._fleet_get(path, params):
                    return
                if path == "/logo.png":  # Circuitry's actual mark, served by Python
                    if _LOGO_PNG is not None:
                        self._send(200, _LOGO_PNG, "image/png")
                    else:
                        self._send(200, _LOGO_SVG, "image/svg+xml")
                    return
                if path == "/jira.png":
                    if _JIRA_PNG is not None:
                        self._send(200, _JIRA_PNG, "image/png")
                    else:
                        self._send(404, "not found", "text/plain")
                    return
                if path == "/logo.svg":
                    self._send(200, _LOGO_SVG, "image/svg+xml")
                    return
                if path == "/login":
                    if self._authed():
                        self._redirect("/")
                    else:
                        self._login_page()
                    return
                if not self._require_auth():
                    return
                if path == "/":
                    self._board_page(params)
                elif path == "/config":
                    self._redirect("/?config=1")
                elif path == "/api/tickets":
                    self._send(200, json.dumps({"tickets": server.board.list()}), "application/json")
                elif path == "/api/cli-models":
                    # What the picked CLI itself accepts (models + efforts),
                    # probed live — the config panel's CLI selector reads it.
                    cli = (params.get("cli") or [""])[0]
                    try:
                        from .models.probe import probe

                        info = probe(cli) if cli else {"models": [], "efforts": []}
                    except Exception as exc:
                        info = {"models": [], "efforts": [], "error": str(exc)}
                    self._send(200, json.dumps(info), "application/json")
                elif path.startswith("/tickets/"):
                    self._redirect("/?selected=%s" % quote(unquote(path[len("/tickets/"):])))
                else:
                    self._send(404, self._page("Not found", "<div class='panel'><h1>Not found</h1></div>"))

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/login":
                    submitted = self._form()
                    given = str(submitted.get("password", ""))
                    given_user = str(submitted.get("username", "") or "")
                    role = "operator"
                    if server.users:
                        entry = server.users.get(given_user)
                        user_ok = entry is not None and hmac.compare_digest(given, entry[0])
                        if user_ok:
                            role = entry[1]
                    else:
                        user_ok = not given_user or given_user == server.expected_username()
                        user_ok = bool(server.password and user_ok
                                       and hmac.compare_digest(given, server.password))
                    if user_ok:
                        token = secrets.token_hex(16)
                        with server._lock:
                            # The audit needs WHO, not just the role: every
                            # human trail row carries the logged-in user.
                            server._sessions[token] = {
                                "role": role,
                                "user": given_user or server.expected_username(),
                            }
                        cookie = "board_session=%s; HttpOnly; Path=/; SameSite=Lax" % token
                        if submitted.get("remember") == "1":
                            cookie += "; Max-Age=2592000"  # 30 days; unchecked = session-only cookie
                        self._redirect("/", {"Set-Cookie": cookie})
                    else:
                        self._login_page("Wrong password.")
                    return
                if path.startswith("/api/fleet/") and path not in ("/api/fleet/connect", "/api/fleet/disconnect"):
                    if self._fleet_post(path, self._form()):
                        return
                if not self._require_auth():
                    return
                if path != "/logout" and self._session_role() == "viewer":
                    self._send(403, self._page(
                        "Read only",
                        "<div class='panel'><h1>Read-only access</h1>"
                        "<p>Your board role is <b>viewer</b>: you can look, "
                        "but changes (moves, gate dispositions, config) belong "
                        "to an operator.</p></div>"))
                    return
                form = self._form()
                if path == "/api/fleet/connect":
                    manager_url = str(form.get("manager_url") or form.get("url") or "").strip().rstrip("/")
                    key = str(form.get("key") or "").strip()
                    if not manager_url or not key:
                        self._fleet_send_json(400, {"error": "Fleet Manager URL and key are required"})
                        return
                    host = self.headers.get("Host") or "127.0.0.1"
                    descriptor = server.descriptor("http://%s" % host)
                    try:
                        enrolled = RemoteFactory(manager_url, timeout=10).enroll(key, descriptor)
                    except FleetError as exc:
                        self._fleet_send_json(exc.status or 502, {"error": str(exc), "detail": exc.body})
                        return
                    save_fleet_credential(server.config.path, {
                        "token": key, "key_id": enrolled.get("key_id"),
                        "factory_ref": enrolled.get("factory_ref"), "manager_url": manager_url})
                    server._fleet_token_explicit = None
                    server.config.save({
                        "fleetManagerUrl": manager_url,
                        "fleetFactoryRef": enrolled.get("factory_ref"),
                        "fleetKeyId": enrolled.get("key_id"),
                        "fleetScopes": enrolled.get("scopes") or [],
                        "fleetConnectedAt": time.time(),
                    })
                    self._fleet_send_json(200, {"ok": True, "factory_ref": enrolled.get("factory_ref"),
                                                "key_id": enrolled.get("key_id"),
                                                "scopes": enrolled.get("scopes") or []})
                    return
                if path == "/api/fleet/disconnect":
                    clear_fleet_credential(server.config.path)
                    server._fleet_token_explicit = None
                    server.config.save({"fleetManagerUrl": None, "fleetFactoryRef": None,
                                        "fleetKeyId": None, "fleetScopes": [], "fleetConnectedAt": None})
                    self._fleet_send_json(200, {"ok": True})
                    return
                if path == "/logout":
                    jar = cookies.SimpleCookie()
                    try:
                        jar.load(self.headers.get("Cookie") or "")
                    except cookies.CookieError:
                        pass
                    token = jar["board_session"].value if "board_session" in jar else ""
                    with server._lock:
                        server._sessions.pop(token, None)
                    self._redirect("/login", {"Set-Cookie": "board_session=; HttpOnly; Path=/; Max-Age=0"})
                    return
                if path == "/config":
                    self._save_config(form)
                    return
                if path == "/api/prefs":
                    patch = {k: form[k] for k in ("collapsed", "order", "widths", "target", "displayMode", "theme") if k in form}
                    # JS sends collapsed/order/widths/target/displayMode/theme; map to config keys.
                    values: Dict[str, Any] = {}
                    if "collapsed" in patch:
                        values["collapsedColumns"] = patch["collapsed"]
                    if "order" in patch:
                        values["columnOrder"] = patch["order"]
                    if "widths" in patch:
                        values["laneWidths"] = patch["widths"]
                    if "target" in patch:
                        values["targetColumn"] = patch["target"]
                    if patch.get("displayMode") in ("list", "kanban"):
                        values["boardDisplayMode"] = patch["displayMode"]
                    if patch.get("theme") in ("light", "dark"):
                        values["boardTheme"] = patch["theme"]
                    if values:
                        server.config.save(values)
                    self._send(200, "{}", "application/json")
                    return
                if path == "/api/rename":
                    kind, key, name = str(form.get("kind", "")), str(form.get("key", "")), str(form.get("name", "")).strip()
                    if kind == "lane" and name:
                        names = server.config.lane_names()
                        names[key] = name
                        server.config.save({"laneNames": names})
                    elif kind == "list" and name:
                        names = server.config.list_names()
                        names[key] = name
                        if key.startswith("custom:"):
                            server.config.save({"listNames": names})
                        else:
                            server.config.save({"listNames": names})
                    self._send(200, "{}", "application/json")
                    return
                if path in ("/plant/pause", "/plant/stop"):
                    # Pause, don't kill: the board stays served; the watcher
                    # simply stops claiming until Run.
                    if server.on_pause is not None:
                        server.on_pause()
                    self._redirect("/")
                    return
                if path == "/plant/play":
                    if server.on_resume is not None:
                        server.on_resume()
                    self._redirect("/")
                    return
                if path == "/tickets":
                    # Short = title; long = first line title, rest description.
                    raw_title = str(form.get("title") or "")
                    lines = raw_title.splitlines()
                    title = lines[0].strip() if lines else ""
                    notes = str(form.get("notes") or "").strip()
                    if not notes and len(lines) > 1:
                        notes = "\n".join(lines[1:]).strip()
                    target = str(form.get("target") or "queued")
                    if title or notes:  # a long commit may land unnamed; the preview names it
                        chosen_kind = str(form.get("kind") or "")
                        ticket: Dict[str, Any] = {
                            "id": "T-%s" % uuid.uuid4().hex[:8], "title": title,
                            "kind": chosen_kind if chosen_kind in ("ticket", "spec") else ("spec" if target == "specs" else "ticket"),
                            "icon": str(form.get("icon") or "✎"),
                            "list": _list_for_column(target),
                            "state": target if target in ("queued", "in-flight", "review", "done", "triage") else "queued",
                            "status": server.queue.get("status"),
                            "labels": [server.queue["label"]] if server.queue.get("label") else [],
                        }
                        if notes:
                            ticket["notes"] = notes
                        lands_as = str(form.get("lands_as") or "")
                        if ticket["kind"] == "spec" and lands_as in ("shared", "branch", "experimental"):
                            ticket["lands_as"] = lands_as
                        if target in ("github", "jira"):
                            # Mirror entry in the provider lane; the real
                            # create lands with the mirroring adapter slice.
                            ticket["issue"] = {"provider": target, "number": "new", "title": title}
                        server.board.add(ticket)
                    self._redirect("/")
                    return
                if path == "/lists":
                    remove = str(form.get("remove") or "").strip()
                    name = str(form.get("name") or "").strip()
                    names = server.config.custom_lists()
                    if remove:
                        server.config.save({"customLists": [n for n in names if n != remove]})
                    elif name:
                        if name not in names:
                            names.append(name)
                        server.config.save({"customLists": names})
                    self._redirect("/")
                    return
                if path.startswith("/tickets/") and (path.endswith("/update") or path.endswith("/comment")):
                    ticket_id = unquote(path[len("/tickets/"):].rsplit("/", 1)[0])
                    try:
                        if path.endswith("/comment"):
                            text = str(form.get("text") or "").strip()
                            if text:
                                server.board.update(ticket_id, trail={
                                    "event": "note", "kind": "note", "text": text,
                                    "actor": self._session_user(), "at": time.time()})
                        else:
                            fields: Dict[str, Any] = {}
                            if "title" in form:
                                fields["title"] = str(form.get("title") or "")
                            if "notes" in form:
                                fields["notes"] = str(form.get("notes") or "")
                            if "priority" in form:
                                try:
                                    fields["priority"] = int(form.get("priority") or 0)
                                except (TypeError, ValueError):
                                    pass
                            if "lands_as" in form:
                                lands = str(form.get("lands_as") or "")
                                if lands in ("shared", "branch", "experimental"):
                                    fields["lands_as"] = lands
                            if fields:
                                server.board.update(ticket_id, trail={
                                    "event": "update", "fields": sorted(fields),
                                    "actor": self._session_user(), "at": time.time()}, **fields)
                    except KeyError:
                        pass
                    self._redirect("/?selected=%s" % quote(ticket_id))
                    return
                if path == "/move":
                    try:
                        raw_ids = str(form.get("ids") or form.get("id") or "")
                        server.reorder_many([p for p in raw_ids.split(",") if p],
                                            str(form.get("to", "")),
                                            str(form.get("before") or "") or None,
                                            actor=self._session_user())
                    except (KeyError, ValueError):
                        pass
                    self._redirect("/")
                    return
                if path == "/spec-split":
                    ticket_id = str(form.get("id", ""))
                    try:
                        server.spec_split(ticket_id)
                    except Exception as exc:
                        _log.warning("spec split failed for %s: %s", ticket_id, str(exc)[:300])
                        # Never silent: the reason lands on the spec's trail
                        # and the redirect carries it to an error banner.
                        try:
                            server.board.update(
                                ticket_id,
                                trail={"event": "spec-split-error", "error": str(exc)[:300],
                                       "via": "served-board"})
                        except Exception:
                            pass
                        self._redirect("/?split_error=%s&msg=%s"
                                       % (quote(ticket_id), quote(str(exc)[:160])))
                        return
                    self._redirect("/")
                    return
                if path in ("/duplicate", "/decline", "/delete", "/dispatch"):
                    try:
                        ticket_id = str(form.get("id", ""))
                        if path == "/duplicate":
                            server.duplicate_ticket(ticket_id)
                        elif path == "/decline":
                            server.decline_ticket(ticket_id)
                        elif path == "/delete":
                            server.delete_ticket(ticket_id)
                        else:
                            server.dispatch_ticket(ticket_id, str(form.get("station", "")))
                    except Exception:
                        pass  # a refused gesture changes nothing (the board reloads as-is)
                    self._redirect("/")
                    return
                if path == "/release":
                    try:
                        server.move_to_column(str(form.get("id", "")), "shipped",
                                              actor=self._session_user())
                    except (KeyError, ValueError):
                        pass
                    self._redirect("/")
                    return
                if path.startswith("/claim/"):
                    server.move(unquote(path[len("/claim/"):]), "in-flight",
                                actor=self._session_user())
                    self._redirect("/")
                    return
                if path.startswith("/gate/"):
                    ticket_id = unquote(path[len("/gate/"):].rsplit("/", 1)[0])
                    server.move(ticket_id, "done" if path.endswith("/approve") else "triage",
                                actor=self._session_user())
                    self._redirect("/")
                    return
                self._send(404, self._page("Not found", "<div class='panel'><h1>Not found</h1></div>"))

            def _login_page(self, error: str = "") -> None:
                body = ("<div class='panel' style='max-width:360px;margin:4rem auto;background:#18181b;border:1px solid #3f3f46;border-radius:10px;padding:1.2rem'>"
                        "<h1 style='font-size:1rem'>Factory board</h1>%s"
                        "<form method='post' action='/login' autocomplete='on'>"
                        "<div class='field'><label>Username</label>"
                        "<input type='text' name='username' id='board-username' autocomplete='username' required value='%s' style='width:100%%;background:#27272a;border:1px solid #3f3f46;border-radius:6px;color:#f4f4f5;padding:.45rem .6rem'></div>"
                        "<div class='field'><label>Password</label>"
                        "<input type='password' name='password' id='board-password' autocomplete='current-password' required autofocus style='width:100%%;background:#27272a;border:1px solid #3f3f46;border-radius:6px;color:#f4f4f5;padding:.45rem .6rem'></div>"
                        "<label style='display:flex;gap:.45rem;align-items:center;color:#a1a1aa;font-size:.82rem;margin-top:.55rem'>"
                        "<input type='checkbox' name='remember' value='1' checked> Remember me on this browser</label>"
                        "<button class='btn-blue' type='submit' style='margin-top:.6rem'>Log in</button></form></div>"
                        % ("<p>%s</p>" % _esc(error) if error else "", _esc(server.expected_username())))
                self._send(401 if error else 200, self._page("Log in", body))

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True,
                                        name="circuitflow-board")
        self._thread.start()
        return self.url or ""

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def _list_for_column(column: str) -> str:
    if column.startswith("custom:"):
        return column[len("custom:"):]
    return column


def _derived_from(ticket: Dict[str, Any], by_id: Dict[str, Any]) -> str:
    parts: List[str] = []
    parent_id = ticket.get("parent_id") or ticket.get("parentId") or ticket.get("parent")
    parent = by_id.get(parent_id) if parent_id else None
    deps = [by_id.get(d) for d in (ticket.get("depends_on") or ticket.get("dependsOn") or [])]
    if parent and parent.get("kind") == "spec" and parent.get("title"):
        parts.append("spec: %s" % parent["title"])
    elif deps and deps[0] and deps[0].get("kind") == "spec" and deps[0].get("title"):
        parts.append("spec: %s" % deps[0]["title"])
    siblings = [d for d in deps if d and d.get("kind") != "spec" and d.get("title")]
    if siblings:
        parts.append("after: %s%s" % (siblings[0]["title"], " +%d" % (len(siblings) - 1) if len(siblings) > 1 else ""))
    return " · ".join(parts)


def _waiting_on(ticket: Dict[str, Any], by_id: Dict[str, Any]) -> str:
    for dep_id in (ticket.get("depends_on") or ticket.get("dependsOn") or []):
        dep = by_id.get(dep_id)
        if dep is None:
            return "waiting on: %s" % dep_id
        if dep.get("kind") != "spec" and dep.get("state") not in ("done", "review"):
            return "waiting on: %s" % (dep.get("title") or dep_id)
    return ""


_STATION_COLORS = {
    "plan": "#90AAE4", "build": "#98BE84", "validate": "#E5A880", "review": "#c084fc",
    "security": "#E36558", "visualqa": "#22c3e6", "integrate": "#FDE89A", "retro": "#a1a1aa",
    "deploy": "#34d399", "release-pr": "#34d399",
}


def _when(entry: Dict[str, Any]) -> str:
    at = entry.get("at")
    if isinstance(at, (int, float)):
        return time.strftime("%b %d %H:%M", time.localtime(at))
    return ""


def _parse_notes(notes: str) -> List[Tuple[str, List[str]]]:
    """Circuitry's parsed-notes view: paragraphs, first-line labels, bullets."""
    sections: List[Tuple[str, List[str]]] = []
    for paragraph in notes.split("\n\n"):
        lines = paragraph.splitlines()
        if not lines:
            continue
        label = ""
        if len(lines) > 1 and len(lines[0]) <= 40 and not lines[0].rstrip().endswith((".", ":", ",")):
            label, lines = lines[0].strip(), lines[1:]
        sections.append((label, lines))
    return sections


def _trail_line(entry: Any) -> str:
    if isinstance(entry, dict):
        bits = [str(entry.get("event") or entry.get("station") or "")]
        for key in ("exit", "summary", "findings", "reason", "disposition"):
            if entry.get(key):
                bits.append("%s: %s" % (key, entry[key]))
        return " — ".join(b for b in bits if b)
    return str(entry)
