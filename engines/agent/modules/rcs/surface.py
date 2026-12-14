"""RCS page bindings derived from visible labels and existing picker semantics."""
from modules.whatsapp.observation import (CAMPAIGN_PICKER_HELPERS, GA_TRACKING_HELPERS, PREVIEW_PAIR_HELPERS,
                                         TAG_CHIP_HELPERS, V2_LABEL_HELPERS)
from modules.whatsapp.page1_transition import CAMPAIGN_DOM

TRANSITION_BINDING = r'''
 const transitionControls=stage=>[...document.querySelectorAll(actionKind)].filter(n=>
   actionable(n)&&actionLabel(n)===(stage==='schedule'?'save and preview':'next step'));
'''

TRANSITION_DISPATCH = r'''(s=>{''' + CAMPAIGN_DOM + TRANSITION_BINDING + r'''
 if(location.href!==s.url||!window.__netcoreRcsGuard||!window.__netcoreV2Guard)
   return 'document_or_guard_changed';
 const candidates=transitionControls(s.stage);
 if(candidates.length!==1)return 'action_not_unique_or_enabled';
 const control=candidates[0];
 if(control!==one(s.selector))return 'action_binding_changed';
 control.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
 if(!control.isConnected||!actionable(control)||control!==one(s.selector))return 'action_binding_changed';
 const r=control.getBoundingClientRect();
 const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
 if(!hit||!control.contains(hit)){
   const popup=one(s.popup_root),banner=one(s.banner_root);
   const dismiss=one(s.dismiss),bannerClose=one(s.banner_close),backdrop=one(s.backdrop);
   const passive=popup?.contains(hit)&&dismiss&&popup.contains(dismiss)?dismiss:
     banner?.contains(hit)&&bannerClose&&banner.contains(bannerClose)?bannerClose:
     backdrop?.contains(hit)?backdrop:null;
   if(!s.popup_recovery||!passive||passive===control||passive.contains(control)){
     const bounds=r=>({x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height)});
     return {result:'action_hit_blocked',obstruction:{
       hit_present:!!hit,tag:hit?.tagName||null,role:hit?.getAttribute('role')||null,
       popup:!!popup?.contains(hit),banner:!!banner?.contains(hit),
       dropdown:!!hit?.closest('[role=listbox],[role=option],mat-option'),
       iframe:hit?.tagName==='IFRAME'?(()=>{
         let origin=null;try{origin=new URL(hit.getAttribute('src')||'about:blank',location.href).origin}catch{}
         const style=getComputedStyle(hit);
         return {src_origin:origin,same_origin:origin===location.origin,
           sandbox:hit.getAttribute('sandbox'),has_srcdoc:hit.hasAttribute('srcdoc'),
           tabindex:hit.getAttribute('tabindex'),position:style.position,pointer_events:style.pointerEvents,
           security_title:/auth|captcha|challenge|sign.?in|verification/i.test(hit.getAttribute('title')||''),
           title_present:hit.hasAttribute('title'),id_present:!!hit.id,name_present:hit.hasAttribute('name')};
       })():null,
       target_bounds:bounds(r),hit_bounds:hit?bounds(hit.getBoundingClientRect()):null,
       viewport:{width:innerWidth,height:innerHeight}}};
   }
   passive.click();
   return 'popup_only';
 }
 const grant={control,kind:s.stage==='schedule'?'draft-preview':null,clicked:false,submitted:false};
 window.__netcoreV2Page1Next=grant;
 try {control.click();return grant.clicked?'dispatched':'unconfirmed';}
 finally {delete window.__netcoreV2Page1Next;}
})(SETTINGS)'''

TTL_DISCOVERY = r'''
 // A TTL heading owns a configuration section, not the send-schedule input.
 const rcsTtlState=()=>{
   const text=n=>campaignText(n?.innerText||n?.textContent||'');
   const title=n=>/^(?:time to live|ttl)$/i.test(text(n).replace(/[\s:*]+$/g,''));
   const painted=n=>visible(n)&&!n.closest('header,nav,aside,[role=navigation],[role=dialog],.md-drppicker');
   const headingQuery='h1,h2,h3,h4,h5,h6,[role=heading],legend,mat-card-title,label,strong,span,div';
   const all=[...document.querySelectorAll(headingQuery)].filter(n=>painted(n)&&title(n));
   const headings=all.filter(n=>!all.some(other=>other!==n&&n.contains(other)));
   const state={status:'SECTION_MISSING',section:null,control:null,mode:null,value:null,
     diagnostics:{heading_count:headings.length,section_count:0,mode_count:0,selected_mode_count:0,control_count:0,controls:[]}};
   if(!headings.length)return state;
   const modeQuery='input[type=radio],[role=radio]';
   const inputQuery='input:not([type=hidden]):not([type=password]):not([type=radio]):not([type=checkbox]):not([type=button]):not([type=submit]),select,[role=combobox]';
   // Diagnostic display discovery is read-only and never substitutes for a
   // bound expiry control. Retain only date-shaped text, never arbitrary prose.
   const displayNodes=root=>{
     const nodes=[...root.querySelectorAll('output,time,[role=textbox],button,[role=button],span,div')].filter(n=>{
       const value=text(n);
       return painted(n)&&value.length<=72&&/\b20\d{2}\b/.test(value)&&
         /^(?:[\d\s:/.,+TZ-]|Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|AM|PM)+$/i.test(value);
     });
     return nodes.filter(n=>!nodes.some(other=>other!==n&&n.contains(other)));
   };
   const roots=[...new Set(headings.map(heading=>{
     let fallback=null;
     for(let n=heading.parentElement,depth=0;n&&n!==document.body&&depth<7;n=n.parentElement,depth++){
       // Never climb into the send card, global form, Summary or page root.
       if(n.matches('main,[role=main],form')||[...n.querySelectorAll(headingQuery)].some(e=>
         painted(e)&&/^(?:when to send|summary|campaign summary)$/i.test(text(e))))break;
       // Radio rows can be siblings of the expiry field. Keep the first
       // scope for diagnostics, but bind the smallest complete TTL owner.
       const modes=n.querySelector(modeQuery);
       if(!fallback&&(modes||n.matches('section,fieldset,mat-card,[role=group],[role=region]')))fallback=n;
       if(modes&&([...n.querySelectorAll(inputQuery)].some(visible)||displayNodes(n).length))return n;
     }
     return fallback;
   }).filter(Boolean))];
   state.diagnostics.section_count=roots.length;
   if(!roots.length)return state;
   if(roots.length>8)return {...state,status:'SECTION_AMBIGUOUS',
     diagnostics:{...state.diagnostics,candidate_limit:true}};
   const owned=n=>visible(n)&&!n.closest('.md-drppicker,[role=dialog],[role=listbox]');
   const inspected=roots.map(root=>{
     const radioNodes=[...root.querySelectorAll(modeQuery)].filter(n=>
       visible(n)||n.type==='radio'&&[...(n.labels||[])].some(visible));
     // Material radio wrappers may describe the same native input.
     const modes=radioNodes.filter(n=>!radioNodes.some(other=>other!==n&&n.contains(other)));
     const selected=modes.filter(n=>n.type==='radio'?n.checked:n.getAttribute('aria-checked')==='true');
     const modeNode=selected.length===1?selected[0]:null;
     const mode=modeNode?campaignText(fieldLabel(modeNode,'dom')).slice(0,120):null;
     const controls=[...root.querySelectorAll(inputQuery)].filter(owned);
     const candidates=controls.filter(n=>!controls.some(other=>other!==n&&n.contains(other)));
     const dates=candidates.filter(n=>n.matches('input[type=date]'));
     const times=candidates.filter(n=>n.matches('input[type=time]'));
     const split=candidates.length===2&&dates.length===1&&times.length===1;
     const controlNode=candidates.length===1?candidates[0]:split?dates[0]:null;
     const diagnostics={mode_count:modes.length,selected_mode_count:selected.length,control_count:candidates.length,
       display_candidates:displayNodes(root).slice(0,6).map(n=>({tag:n.tagName,role:n.getAttribute('role'),
         displayed_value:text(n),aria_controls_present:n.hasAttribute('aria-controls'),
         readonly:n.getAttribute('aria-readonly')==='true'})),
       controls:candidates.slice(0,6).map(n=>({tag:n.tagName,role:n.getAttribute('role'),
         label:campaignText(fieldLabel(n,'dom')||n.getAttribute('placeholder')||'').slice(0,120),
         disabled:!!n.disabled||n.getAttribute('aria-disabled')==='true',readonly:!!n.readOnly}))};
     const status=!candidates.length?'CONTROL_MISSING':candidates.length!==1&&!split?'CONTROL_AMBIGUOUS':
       !modeNode||!/^specific date and time$/i.test(mode||'')?'MODE_UNVERIFIED':
       candidates.some(n=>n.disabled||n.getAttribute('aria-disabled')==='true')?'CONTROL_DISABLED':'BOUND';
     const value=split?(dates[0].value&&times[0].value?dates[0].value+'T'+times[0].value:''):
       controlNode?campaignText(controlNode.matches('select')?controlNode.selectedOptions[0]?.textContent:
         controlNode.value??controlNode.innerText):null;
     return {root,modeNode,controlNode,status,mode,value,diagnostics};
   });
   // A Summary label has no mode control. Nested aliases count once only when
   // they bind the exact same checked radio and expiry node, never just equal text.
   const configurations=inspected.filter(row=>row.diagnostics.mode_count>0).filter(row=>
     !inspected.some(other=>other!==row&&row.status==='BOUND'&&other.status==='BOUND'&&
       row.modeNode===other.modeNode&&row.controlNode===other.controlNode&&row.root.contains(other.root)));
   state.diagnostics.configuration_count=configurations.length;
   state.diagnostics.candidates=inspected.map((row,index)=>({candidate:index,status:row.status,
     tag:row.root.tagName,role:row.root.getAttribute('role'),mode:row.mode,...row.diagnostics,
     nested_in:inspected.flatMap((other,i)=>other!==row&&other.root.contains(row.root)?[i]:[])}));
   if(configurations.length>1||!configurations.length&&inspected.length>1)return {...state,status:'SECTION_AMBIGUOUS'};
   const chosen=configurations.length===1?configurations[0]:inspected[0]; // Unique scope only.
   const control=chosen.controlNode;
   return {...state,status:chosen.status,section:cssPath(chosen.root),control:control?cssPath(control):null,
     mode:chosen.mode,value:chosen.status==='BOUND'?chosen.value:null,
     diagnostics:{...state.diagnostics,...chosen.diagnostics}};
 };
'''

SURFACE = r'''(s=>{''' + V2_LABEL_HELPERS + TAG_CHIP_HELPERS + CAMPAIGN_PICKER_HELPERS + GA_TRACKING_HELPERS + CAMPAIGN_DOM + TRANSITION_BINDING + TTL_DISCOVERY + PREVIEW_PAIR_HELPERS + r'''
 const clean=value=>campaignText(value).replace(/[\s:*]+$/g,'');
 const exact=(x,names)=>names.some(name=>norm(clean(x))===norm(name));
 const list=(root,query)=>[...root.querySelectorAll(query)].filter(visible);
 const oneOf=rows=>rows.length===1?rows[0]:null;
 const leaf=rows=>rows.filter(n=>!rows.some(other=>other!==n&&n.contains(other)));
 const label=e=>fieldLabel(e,'dom')||e.getAttribute('placeholder')||'';
 const headings='h1,h2,h3,h4,h5,h6,[role=heading],legend,mat-card-title,mat-expansion-panel-header';
 const summaries=list(document,'aside,section,mat-expansion-panel,[role=region],div').filter(e=>{
   if(exact(e.getAttribute('aria-label'),['Summary','Campaign Summary']))return true;
   return [...e.children].some(n=>visible(n)&&!n.querySelector('input,select,textarea')&&
     exact(n.innerText,['Summary','Campaign Summary']));
 });
 const summary=oneOf(leaf(summaries));
 const summaryAreas=summary?[summary]:[];
 const finalHeading=oneOf(leaf(list(document,headings).filter(n=>exact(n.innerText,['Preview','Campaign Preview',...(s.preview_headings||['RCS Campaign Preview','RCS Preview'])]))));
 // SMS live 37642105: Netcore's shared Preview page has no landmark; its "Campaign details" heading and
 // the Label:/value rows share the smallest ancestor that also shows the exact approved campaign name.
 const nameScope=s.preview_name_scope&&finalHeading?(()=>{
   for(let n=finalHeading.parentElement,i=0;n&&n!==document.body&&i<10;n=n.parentElement,i++)
     if(campaignText(n.innerText).includes(s.values.campaign_name))return n;
   return null;})():null;
 const finalRoot=s.preview_name_scope?nameScope:
   finalHeading?.closest('main,[role=main],[role=tabpanel],section')||finalHeading?.parentElement;
 const rowElements='dt,dd,th,td,label,li,span,div,p,strong,mat-panel-title,mat-chip,mat-chip-row';
 const pairCache=new Map();
 const orderedPairs=root=>{if(!pairCache.has(root))pairCache.set(root,previewPairsIn(root,visible));return pairCache.get(root);};
 const rows=(roots,names)=>roots.flatMap(root=>{
   const inline=n=>{
     const text=n.innerText||'';
     const match=text.match(/^([^:\n]+)\s*[:\uFF1A]\s*(\S[^\n]*)$/);
     return match&&exact(match[1],names)?campaignText(match[2]):null;
   };
   const inlineValues=leaf(list(root,rowElements).filter(n=>inline(n))).map(inline);
   const pairedValues=leaf(list(root,rowElements).filter(n=>exact(n.innerText,names))).map(n=>{
    if(n.tagName==='DT'&&n.nextElementSibling?.tagName==='DD')return campaignText(n.nextElementSibling.innerText);
    if(n.tagName==='TH'&&n.nextElementSibling?.tagName==='TD')return campaignText(n.nextElementSibling.innerText);
    const sibling=n.nextElementSibling;
    if(sibling&&visible(sibling)&&!sibling.querySelector('input,select,textarea')&&
       !sibling.matches('input,select,textarea')&&n.parentElement!==root&&n.parentElement.children.length<=3)
      return campaignText(sibling.innerText);
    const parent=n.parentElement;
    if(parent&&parent!==root&&parent.children.length<=3&&!parent.querySelector('input,select,textarea'))
      return campaignText(parent.innerText).slice(campaignText(n.innerText).length).replace(/^\s*:\s*/,'').trim();
    return '';
   });
   // Preview only (live d7961fc8, 0e50131c): "Label:" and value rendered as alternating cells of one row. There the
   // shared ordered pairing (PREVIEW_PAIR_HELPERS) is authoritative: the sibling/parent pairing reads nothing and the
   // inline pattern reads the concatenated row. Rows holding one pair keep the readings above unchanged.
   const alternating=s.stage==='preview'?orderedPairs(root).filter(p=>p.reason==='READ_ALTERNATING'&&
     exact(p.label_text,names)).map(p=>campaignText(p.value)):[];
   if(alternating.length)return alternating;
   return [...inlineValues,...pairedValues];
 }).filter(value=>value&&(s.stage!=='preview'||!/[:\uFF1A]$/.test(value))&&!/^(?:[-\u2013\u2014]+|\.{2,}|n\/a)$/i.test(value));
 const uniqueValue=values=>[...new Set(values)].length===1?values[0]:null;
 // One approved value or several: all of them, in any order, and nothing else.
 const listOf=wanted=>[].concat(wanted);
 const sameSet=(found,wanted)=>{const want=listOf(wanted);
   return !!found&&found.length===want.length&&want.every(v=>found.includes(v));};
 // Displayed text for several values: complete, incomplete (the page shortens long lists) or different.
 const listStatus=(values,wanted)=>{
   const parts=[...new Set(values.flatMap(v=>v.split(/\s*,\s*/)).filter(Boolean))].filter(v=>!/^\+\s*\d+(?:\s*more)?$/i.test(v));
   if(!parts.length)return 'UNREADABLE';
   if(parts.some(v=>!wanted.includes(v)))return 'MISMATCH';
   return wanted.every(v=>parts.includes(v))?'MATCH':'UNREADABLE';};
 const matching=(actual,wanted)=>Array.isArray(wanted)?listStatus(actual===null?[]:[actual],wanted)==='MATCH':typeof wanted==='boolean'
   ? exact(actual,wanted?['On','Enabled','Yes','True','Send later']:['Off','Disabled','No','False'])
   : ['Lists/Segments','Segments/Lists'].includes(wanted)?exact(actual,['Lists/Segments','Lists / Segments','Segments/Lists','Segments / Lists']):actual===wanted;
 const summaryLabels={campaign_name:['Campaign name'],bot_name:['Bot name','Bot'],
   tags:['Tags','Tag','Campaign tags'],google_analytics_tracking:['Google Analytics tracking','GA tracking','Enable Google Analytics tracking'],
   audience_type:['Audience type','Audience mode'],include:['Include list/segment','Included list/segment','Included Audience','Include Audience','Target audience'],
   exclude_enabled:['Exclude enabled','Exclusion enabled','Exclude lists/segments enabled'],exclude:['Exclude list/segment','Excluded list/segment','Excluded Audience','Exclude Audience'],
   template_name:['Template','Template name'],send_later:['When to send','Send mode'],
   schedule:['Scheduled date and time','Schedule','Send date and time'],ttl:['Time to live','TTL'],timezone:['Timezone','Time zone'],
   ...(s.summary_labels||{})};
 const controls={text:'input:not([type=password]):not([type=hidden]):not([type=email]):not([type=search]):not([type=radio]):not([type=checkbox])',
   retained:'input:not([type=password]):not([type=hidden]):not([type=email]):not([type=search]):not([type=radio]):not([type=checkbox])',
   picker:'select,[role=combobox],button[aria-haspopup]',tag:'input[role=combobox],[role=combobox],button[aria-haspopup]',
   switch:'input[type=checkbox],[role=switch],[role=checkbox]',radio:'input[type=radio],[role=radio]'};
 const owners=(s.stage==='audience'||s.stage==='content')?campaignPickerOwners(s.stage):{};
 const tagsRoot=e=>e.closest('mat-form-field,[role=group]')||e.parentElement;
 const chipLabels=(e,wanted)=>list(tagsRoot(e),'mat-chip,mat-chip-row,mat-chip-option,[role=option][aria-selected=true]').map(chip=>{
   const label=chipParts(chip,'\u00d7').label;
   if(listOf(wanted).includes(label))return label;
   const marker=oneOf([...chip.querySelectorAll('button,mat-icon')].filter(n=>visible(n)&&
     (n.hasAttribute('matchipremove')||n.matches('[aria-label^=Remove]'))));
   return campaignText(collectChipLabel(chip,marker));
 });
 const hits={};
 const ga=s.stage==='setup'?gaTrackingOwners(document.body):null;
 const gaAnchors=ga?gaLeaves(document.body,gaLabels).filter(e=>!summary?.contains(e)&&
   !e.closest('header,nav,[role=navigation],[role=dialog]')):[];
 const gaNearby=new Set();
 for(const anchor of gaAnchors){
   for(let p=anchor.parentElement,i=0;p&&p!==document.body&&i<6;p=p.parentElement,i++){
     const switches=[...p.querySelectorAll(gaSwitches)].filter(e=>gaVisible(e)||[...(e.labels||[])].some(gaVisible));
     if(switches.length){if(switches.length===1)gaNearby.add(switches[0]);break;}
   }
 }
 const gaAssociated=ga?.owners.ga_tracking||oneOf([...gaNearby]);
 const isBannerClose=e=>actionable(e)&&!e.matches('a,[type=submit]')&&
   /^(?:close(?: banner| notification| important update)?|dismiss(?: banner| notification| important update)?|x|\u00d7|\u2715)$/i.test(
     campaignText(e.getAttribute('aria-label')||e.getAttribute('title')||e.innerText));
 const scopedRcsBanners=new Set();
 if(s.stage==='setup'){
   const titles=leaf(list(document,'h1,h2,h3,h4,h5,[role=heading],strong,b,span,div')
     .filter(n=>exact(n.innerText,['Important Update'])));
   for(const title of titles){
     for(let root=title.parentElement,i=0;root&&root!==document.body&&i<7;root=root.parentElement,i++){
       if(root.matches('main,[role=main],form')||root.querySelector('input,textarea,select,[role=combobox]'))break;
       if(!/\brcs\s+price\s+revision\b/i.test(campaignText(root.innerText)))continue;
       const boundary=root.closest('[role=alert],[role=status],[role=alertdialog],[role=dialog],dialog,aside,section,[role=region]');
       const parent=root.parentElement;
       const siblingClose=parent&&parent!==document.body&&
         !parent.matches('main,[role=main],form')&&[...parent.children].some(n=>n!==root&&isBannerClose(n))&&
         ![...parent.children].some(n=>n!==root&&visible(n)&&!isBannerClose(n)) ? parent:null;
       const candidate=boundary&&boundary.contains(root)?boundary:siblingClose||root;
       const otherHeading=list(candidate,'h1,h2,h3,h4,h5,h6,[role=heading]').some(n=>n!==title&&!n.contains(title));
       const otherRegion=list(candidate,'[role=alert],[role=status],[role=alertdialog],[role=dialog],dialog,aside,section,[role=region]')
         .some(n=>!n.contains(title));
       scopedRcsBanners.add(otherHeading||otherRegion||candidate.querySelector('input,textarea,select,[role=combobox]')
         ? root: candidate);
       break;
     }
   }
 }
 const rcsBanner=oneOf([...scopedRcsBanners]);
 const bannerClose=rcsBanner?oneOf(list(rcsBanner,'button,[role=button]').filter(isBannerClose)):null;
 const recoveryOverlays=['setup','audience','content'].includes(s.stage)?list(document,'dialog[open],[role=dialog],[role=alertdialog],.cdk-overlay-pane')
   .filter(e=>!e.querySelector('input,select,textarea,[contenteditable=true],[role=listbox],[role=option]')&&
     !e.closest('header,nav,[role=navigation]')):[];
 const overlay=oneOf(leaf(recoveryOverlays));
 const passiveButtons=overlay?list(overlay,'button,[role=button]').filter(e=>actionable(e)&&
   !e.matches('a,[type=submit]')&&/^(?:close|dismiss|got it|skip(?: tour)?|end tour)$/i.test(
     campaignText(e.getAttribute('aria-label')||e.getAttribute('title')||e.innerText))):[];
 const popupDismiss=oneOf(passiveButtons);
 const overlayContainer=overlay?.closest('.cdk-overlay-container');
 const popupBackdrop=overlayContainer&&recoveryOverlays.length===1?
   oneOf(list(overlayContainer,'.cdk-overlay-backdrop.cdk-overlay-backdrop-showing')):null;

 const switchDiagnostics={};
 // SMS templates are a gallery of cards; after Use, a summary with "Change Template" replaces it (both read as the
 // deterministic script reads them, live 20261207-133000). Verified only by the exact name and Template ID.
 const smsGallery=(name,id)=>{
   const own=n=>campaignText([...n.childNodes].filter(c=>c.nodeType===3).map(c=>c.textContent).join(' '));
   const path=n=>n&&visible(n)?cssPath(n):null;
   const out={selected:false,change:null,heading:null,toggle:null,search:null,searched:false,listed:0,card:null,menu:null,use:null};
   const all=list(document,'body *');
   const change=oneOf(all.filter(n=>n.matches('button,[role=button],a')&&
     /^change template$/i.test(campaignText(n.innerText)||campaignText(n.getAttribute('aria-label')))));
   if(change){
     out.change=path(change);
     const idOf=n=>/^Template ID\s*:{1,2}\s*(\d+)$/i.exec(campaignText(n.innerText))?.[1]??null;
     const ids=all.filter(n=>idOf(n)&&![...n.children].some(c=>idOf(c)===idOf(n)));
     for(let owner=change.parentElement;owner&&owner!==document.body;owner=owner.parentElement){
       const found=ids.filter(n=>owner.contains(n));
       if(found.length>1)break;
       if(!found.length)continue;
       out.selected=idOf(found[0])===id&&all.filter(n=>owner.contains(n)&&own(n)===name).length===1;
       if(out.selected)break;
     }
     return out;
   }
   const heading=oneOf(list(document,'h1,h2,h3,h4,h5,h6,strong').filter(n=>
     /^select from existing templates$/i.test(campaignText(n.textContent))));
   if(!heading)return out;
   out.heading=path(heading);
   const bar=oneOf([...document.querySelectorAll('nxt-search-bar[sit="sms-template-search"]')]);
   if(bar){
     const input=oneOf([...bar.querySelectorAll('input')].filter(n=>!n.disabled&&!n.readOnly&&visible(n)));
     out.search=path(input);out.searched=!!input&&input.value===name;
     if(!input)out.toggle=path(oneOf(list(bar,'mat-icon.mat-search-icon-search')));
   }
   const cards=list(document,'nxt-sms-saved-template .sms-template-thumbnail');
   out.listed=cards.length;
   const nameOf=c=>{const n=c.querySelectorAll('[id^="preview_template_button_"]');return n.length===1?campaignText(n[0].textContent):null;};
   const cardId=c=>{const ids=[...c.querySelectorAll('span')].map(n=>/^ID:\s*(\d+)$/i.exec(campaignText(n.textContent))?.[1]).filter(Boolean);
     return ids.length===1?ids[0]:null;};
   const card=oneOf(cards.filter(c=>nameOf(c)===name&&cardId(c)===id));
   if(!card)return out;
   out.card=path(card);
   const menu=oneOf([...card.querySelectorAll('.nxt-hover-action-btn button[aria-haspopup="menu"]')]);
   out.menu=path(menu);
   const popup=menu&&menu.getAttribute('aria-expanded')==='true'?document.getElementById(menu.getAttribute('aria-controls')||''):null;
   if(popup&&visible(popup))out.use=path(oneOf(list(popup,'[role=menuitem]').filter(n=>/^use\W*$/i.test(campaignText(n.innerText)))));
   return out;
 };
 for(const [key,spec] of Object.entries(s.fields)){
   if(spec.kind==='gallery'){
     const gallery=smsGallery(s.values[key],s.values.template_id);
     const control=gallery.change||gallery.search||gallery.toggle||gallery.heading;
     if(control){
       const r=one(control).getBoundingClientRect();
       hits[key]={control,target:null,native:false,selected:gallery.selected,gallery,
         rect:{x:r.x,y:r.y,width:r.width,height:r.height}};
     }
     continue;
   }
   if(!controls[spec.kind])continue;
   let candidates=[...document.querySelectorAll(controls[spec.kind])].filter(e=>
     (visible(e)||[...(e.labels||[])].some(visible))&&exact(label(e),spec.labels)&&
     !e.closest('[role=listbox],mat-expansion-panel,header,nav,[role=navigation]'));
   if(key==='google_analytics_tracking'&&gaAssociated){
     if(!candidates.length||candidates.every(e=>e===gaAssociated))candidates=[gaAssociated];
     else candidates=[];
   }
   if(!candidates.length){
     const owned=owners[{include:'include_audience',exclude:'exclude_audience',template_name:'template'}[key]];
     if(owned)candidates=[owned];
   }
   if(!candidates.length&&key==='sms_channel'){
     // Live 9a0876f9: SMS Content's channel combobox has no exact label (SMS_PICKER_CONTROL_UNBOUND). The script's
     // live-verified rule (engines/script SMS_CHANNEL) and the earlier SMS agent's companion rule: the one visible
     // combobox whose name says channel and not sender, domain, type, category or group.
     const named=[...document.querySelectorAll(controls.picker)].filter(e=>visible(e)&&
       /\bchannel\b/i.test(label(e))&&!/\b(?:sender|domain|type|category|group)\b/i.test(label(e))&&
       !e.closest('[role=listbox],mat-expansion-panel,header,nav,[role=navigation]'));
     if(named.length===1)candidates=named;
   }
   if(!candidates.length&&(spec.kind==='tag'||spec.kind==='picker'||spec.kind==='switch')){
     // Live cefbef90: WhatsApp's "Contact limit" is a role=heading followed by an unlabeled switch.
     const anchors=leaf(list(document,'label,mat-label,span,div,h1,h2,h3,h4,h5,h6,[role=heading]').filter(n=>
       exact(n.innerText,spec.labels)&&!n.closest('header,nav,[role=listbox],mat-expansion-panel')));
     const nearby=new Set();
     for(const anchor of anchors){
       for(let n=anchor.parentElement,i=0;n&&n!==document.body&&i<4;n=n.parentElement,i++){
         const options=leaf(list(n,controls[spec.kind]));
         if(options.length){if(options.length===1)nearby.add(options[0]);break;}
       }
     }
     if(nearby.size===1)candidates=[...nearby];
     // Retained evidence for an unbound switch: how many exact label anchors, and how many switches the nearest
     // ancestor of each held (live cefbef90 kept no DOM for Contact limit).
     if(spec.kind==='switch'&&nearby.size!==1)switchDiagnostics[key]={anchors:anchors.length,
       anchor_tags:anchors.slice(0,4).map(n=>n.getAttribute('role')==='heading'?'heading':n.localName.slice(0,12)),
       nearest_switch_counts:anchors.slice(0,4).map(anchor=>{
         for(let n=anchor.parentElement,i=0;n&&n!==document.body&&i<4;n=n.parentElement,i++){
           const found=leaf(list(n,controls[spec.kind])).length;if(found)return found;}
         return 0;})};
   }
   const e=oneOf(candidates);
   if(!e)continue;
   let target=e;
   if(spec.kind==='radio'||spec.kind==='switch'){
     const associated=[...(e.labels||[])].filter(n=>actionable(n)&&n.control===e&&
       (exact(n.innerText,spec.labels)||key==='google_analytics_tracking'&&e===gaAssociated));
     if(associated.length===1)target=associated[0];
   }
   let selected=false;
   const wanted=s.values[key];
   if(spec.kind==='text')selected=e.value===wanted;
   if(spec.kind==='retained')selected=e.value.trim()!=='';  // the application's own value: any
   let next=listOf(wanted)[0];  // the approved value to choose now: the first one not selected yet
   if(spec.kind==='switch'||spec.kind==='radio'){
     const actual=e.matches('input')?e.checked:e.getAttribute('aria-checked');
     const expected=spec.kind==='radio'?true:wanted;
     selected=typeof actual==='boolean'?actual===expected:actual===String(expected);
   }
   if(spec.kind==='picker'){
     const picked=e.matches('select')?[campaignText(e.selectedOptions[0]?.textContent)]:campaignSelection(e);
     const chip=[...e.querySelectorAll('mat-chip,mat-chip-row,mat-chip-option,[role=option][aria-selected=true]')].some(visible);
     next=listOf(wanted).find(v=>!(picked||[]).includes(v))??next;
     selected=sameSet(picked,wanted)&&(!['include','exclude'].includes(key)||chip||
       [...e.querySelectorAll('button,mat-icon,[role=button]')].some(n=>visible(n)&&['x','\u00d7','\u2715'].some(mark=>chipActionCue(n,mark))));
   }
   if(spec.kind==='tag'){
     const picked=chipLabels(e,wanted);
     next=listOf(wanted).find(v=>!picked.includes(v))??next;
     selected=sameSet(picked,wanted);
   }
   hits[key]={control:cssPath(e),target:actionable(target)&&!e.disabled&&!(spec.kind==='retained'&&(e.readOnly||e.getAttribute('aria-disabled')==='true'))?cssPath(target):null,
      native:e.tagName==='SELECT',selected,rect:{x:target.getBoundingClientRect().x,y:target.getBoundingClientRect().y,
        width:target.getBoundingClientRect().width,height:target.getBoundingClientRect().height}};
   if(s.picker!==key)continue;
   const associatedIds=new Set([e.id,target.id].filter(Boolean));
   const ids=((e.getAttribute('aria-controls')||'')+' '+(e.getAttribute('aria-owns')||'')).trim().split(/\s+/).filter(Boolean);
   const ownedPopup=n=>visible(n)&&n.matches('[role=listbox],[role=dialog],[role=menu],mat-autocomplete,div')&&
     !e.contains(n)&&!n.contains(e);
   const declared=[...new Set(ids.map(id=>document.getElementById(id)).filter(ownedPopup))];
   const labelled=list(document,'[role=listbox],mat-autocomplete').filter(n=>ownedPopup(n)&&
     (n.getAttribute('aria-labelledby')||'').split(/\s+/).some(id=>associatedIds.has(id)));
   const descendant=document.getElementById(e.getAttribute('aria-activedescendant')||'');
   const activePopup=descendant?.closest('[role=listbox],mat-autocomplete');
   const popup=oneOf(declared.length?declared:[...new Set([...labelled,...(ownedPopup(activePopup)?[activePopup]:[])])]);
   const expanded=e.getAttribute('aria-expanded')||target.getAttribute('aria-expanded');
   const focusOwned=e.contains(document.activeElement)||target.contains(document.activeElement)||
     !!popup&&popup.contains(document.activeElement);
   let search=null, choice=null, optionCount=0;
   if(popup){
     search=oneOf(list(popup,'input[type=search],input[type=text],input:not([type])').filter(actionable));
     if(!search&&e.matches('input[role=combobox]')&&actionable(e))search=e;
     const candidates=list(popup,'[role=option],mat-option').filter(actionable);
     optionCount=candidates.length;
     if(spec.kind==='tag'){
       const existing=candidates.map(n=>exactTagAddAction(n,next)).filter(Boolean);
       choice=oneOf(existing);
     }else{
       choice=oneOf(candidates.filter(n=>campaignOptionExact(n,next,key==='template_name'?'template':key)));
     }
   }
   const nativeOptions=e.matches('select')?[...e.options].filter(o=>!o.disabled&&
     !o.closest('optgroup[disabled]')&&campaignText(o.textContent)===next&&
     [...e.options].filter(candidate=>candidate.value===o.value).length===1):[];
   hits[key].picker={missing:spec.kind==='tag'?listOf(wanted).filter(v=>!chipLabels(e,wanted).includes(v)).length
        :listOf(wanted).filter(v=>!(campaignSelection(e)||[]).includes(v)).length,
      next_index:listOf(wanted).indexOf(next),
      popup:popup?cssPath(popup):null,search:search?cssPath(search):null,searched:!!search&&search.value===next,
      option:choice&&actionable(choice)?cssPath(choice):null,option_count:optionCount,
      expanded:expanded==='true'?true:expanded==='false'?false:null,focus_owned:focusOwned,
      known_selection:spec.kind==='tag'?[...tagsRoot(e).querySelectorAll('mat-chip,mat-chip-row,mat-chip-option')].filter(visible).map(n=>campaignText(n.innerText))
        :e.matches('select')?[e.value]:campaignSelection(e),
      option_ready:!!choice,ownership_method:popup?(declared.length?'aria_controls':labelled.includes(popup)?'aria_labelledby':'active_descendant'):null,
      native_value:nativeOptions.length===1?nativeOptions[0].value:null};
 }
 const summaryStatus=Object.fromEntries(Object.entries(s.values).filter(([key])=>summaryLabels[key])
   .map(([key,wanted])=>{
     const values=rows(summaryAreas,summaryLabels[key]).filter(value=>
       !Object.values(summaryLabels).some(labels=>exact(value,labels))&&
       (typeof wanted!=='boolean'||exact(value,['On','Off','Enabled','Disabled','Yes','No','Send later','Send now'])));
     if(Array.isArray(wanted))return [key,listStatus(values,wanted)];
     return [key,values.length===0?'UNREADABLE':values.every(value=>matching(value,wanted))?'MATCH':'MISMATCH'];
   }));
 const summaryMatches=Object.fromEntries(Object.entries(summaryStatus).map(([key,status])=>[key,status==='MATCH']));
 // RCS live 36ddb6c2: the Observer-protected campaign/campaign/preview?channel&id page names no heading (no
 // "Campaign details"; its section headings are unnamed). Without a recognized heading the Preview is identified
 // by that protected route (checked before this script runs), the final action, the absence of Save and Preview
 // and exactly one "Campaign name" row showing the exact approved name; rows are then read in that document.
 const nameAnchored=s.stage==='preview'&&!finalHeading&&
   uniqueValue(rows([document.body],summaryLabels.campaign_name))===s.values.campaign_name;
 const previewRoot=finalRoot||(nameAnchored?document.body:null);
 const previewRows={};
 for(const [key,names] of Object.entries(summaryLabels)){
   const actual=uniqueValue(rows(previewRoot?[previewRoot]:[],names));
   if(['schedule','timezone','ttl'].includes(key))previewRows[key]=actual;
   else if((s.preview_optional||['audience_type','exclude_enabled']).includes(key)&&actual===null)previewRows[key]=null;
   else if(Array.isArray(s.values[key])){
     const status=listStatus(rows(previewRoot?[previewRoot]:[],names),s.values[key]);
     previewRows[key]=status==='UNREADABLE'?null:status==='MATCH';
   }
   else if(Object.hasOwn(s.values,key))previewRows[key]=matching(actual,s.values[key]);
 }
 // Why each Preview row was or was not read: how it was identified, and per contract key the number of displayed
 // labels, their pairing reasons and the number of distinct values read. Values never leave the page.
 const previewDiagnostics=s.stage==='preview'?{heading:!!finalHeading,heading_scope:!!finalRoot,name_anchored:nameAnchored,
   rows:Object.fromEntries(Object.entries(summaryLabels).map(([key,names])=>{
     const labelled=previewRoot?orderedPairs(previewRoot).filter(p=>exact(p.label_text,names)):[];
     const shown=rows(previewRoot?[previewRoot]:[],names);
     // Live 05ece00e: one Google Analytics row was read and did not match. For a yes/no field, the shape of what
     // was shown (an on word, an off word, or other text and its length), never the text itself.
     const shape=typeof s.values[key]==='boolean'&&shown.length?[...new Set(shown)].slice(0,3).map(v=>
       exact(v,['On','Enabled','Yes','True'])?'on_word':exact(v,['Off','Disabled','No','False'])?'off_word':
       'other_'+String(campaignText(v).length)):undefined;
     return [key,{labels:labelled.length,reasons:[...new Set(labelled.map(p=>p.reason))],
       distinct_values:new Set(shown).size,...(shape?{value_shapes:shape}:{})}];}))}:null;
 const ttlState=s.stage==='schedule'&&s.ttl!==false?rcsTtlState():null;
 // Labeled Summary rows of the committed schedule (live 9453a84f: the applied value and the default TTL
 // were displayed while the TTL section bound no control). Date/zone-shaped values only.
 const labeledRows=s.stage==='schedule'?Object.fromEntries(['schedule','timezone','ttl'].map(key=>{
   const value=uniqueValue(rows(summaryAreas,summaryLabels[key]).filter(v=>!Object.values(summaryLabels).some(
     labels=>exact(v,labels))));
   return [key,value&&value.length<=72&&/^[\w\s:/.,+()-]+$/.test(value)?value:null];})):null;
 // Live e7f2a87b/9453a84f: the labeled pairing above read nothing. The Summary region holding "When to send:"
 // (the shared calendar view's region) displayed the schedule and TTL as date-shaped leaves, and a "Time to live"
 // title. The TTL is the date owned by that title's row (else the first date after it); the schedule is the
 // region's one other date. Any ambiguity leaves both unread.
 const ownedRows=s.stage==='schedule'?(()=>{
   const text=n=>campaignText(n?.innerText||n?.textContent||'');
   const painted=n=>visible(n)&&!n.closest('header,nav,[role=navigation],[role=dialog],.md-drppicker');
   const dated=v=>v.length<=72&&/\b20\d{2}\b/.test(v)&&/^(?:[\d\s:/.,+TZ-]|Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|AM|PM)+$/i.test(v);
   const editable='input:not([type=radio]):not([type=checkbox]):not([type=hidden]),select,textarea';
   const regions=[...document.querySelectorAll('mat-expansion-panel,aside,[role=region],section')].filter(n=>
     painted(n)&&/when to send\s*:/i.test(text(n))&&![...n.querySelectorAll(editable)].some(visible));
   const leaves=regions.filter(n=>!regions.some(o=>o!==n&&n.contains(o)));
   const out={schedule:null,timezone:null,ttl:null,diagnostics:{regions:leaves.length,ttl_titles:0,dates:0,ttl_basis:null}};
   if(leaves.length!==1)return out;
   const root=leaves[0];
   const titles=[...root.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading],dt,th,label,strong,span,div,p')].filter(n=>
     painted(n)&&/^(?:time to live|ttl)$/i.test(text(n).replace(/[\s:*]+$/g,'')));
   const titleLeaves=titles.filter(n=>!titles.some(o=>o!==n&&n.contains(o)));
   const nodes=[...root.querySelectorAll('output,time,dd,td,span,div,p,strong')].filter(n=>painted(n)&&dated(text(n)));
   const dates=nodes.filter(n=>!nodes.some(o=>o!==n&&n.contains(o)));
   Object.assign(out.diagnostics,{ttl_titles:titleLeaves.length,dates:dates.length});
   if(titleLeaves.length!==1||!dates.length||dates.length>2)return out;
   const title=titleLeaves[0];
   let ttl=null;
   for(let n=title.parentElement;n&&root.contains(n);n=n.parentElement){
     const own=dates.filter(d=>n.contains(d));
     if(!own.length)continue;
     if(own.length===1){ttl=own[0];out.diagnostics.ttl_basis='ROW_OWNER';}
     break;
   }
   if(!ttl){
     const following=dates.filter(d=>title.compareDocumentPosition(d)&Node.DOCUMENT_POSITION_FOLLOWING);
     if(following.length){ttl=following[0];out.diagnostics.ttl_basis='FOLLOWING_TITLE';}
   }
   if(!ttl)return out;
   const others=dates.filter(d=>d!==ttl);
   out.ttl=text(ttl);
   out.schedule=others.length===1?text(others[0]):null;
   return out;
 })():null;
 const summaryRows=labeledRows?{schedule:labeledRows.schedule??ownedRows.schedule,
   timezone:labeledRows.timezone,ttl:labeledRows.ttl??ownedRows.ttl,
   basis:{schedule:labeledRows.schedule?'LABELED':ownedRows.schedule?'SUMMARY_REGION':null,
          ttl:labeledRows.ttl?'LABELED':ownedRows.ttl?'SUMMARY_REGION':null},
   diagnostics:ownedRows.diagnostics}:null;
 const ttlValue=ttlState?.status==='BOUND'?ttlState.value:null;
 const preview=campaignPreviewRegion();
 // An SMS gallery template has no message preview; its summary already proved the exact name and Template ID.
 const messagePopulated=!!hits.template_name?.gallery?.selected||!!preview&&(
   campaignText(preview.innerText).replace(/^(?:template|message|rcs|live)?\s*preview\s*/i,'').length>0||
   [...preview.querySelectorAll('img,video')].some(n=>visible(n)&&n.currentSrc));
 const actions=list(document,'button,[role=button],input[type=submit]');
 const advance=oneOf(transitionControls(s.stage));
 const stopAction=actions.some(n=>/^(?:save & publish|save and publish|publish|activate|send|launch)$/i.test(actionLabel(n)));
 const errors=list(document,'[role=alert],mat-error,.mat-mdc-form-field-error');
 const nameControl=hits.campaign_name&&document.querySelector(hits.campaign_name.control);
 const duplicate=errors.some(n=>/\balready (?:exists|in use)\b|\bduplicate\b/i.test(n.innerText)&&
   (/campaign|name/i.test(n.innerText)||nameControl?.closest('mat-form-field')?.contains(n)));
 const boundFields=Object.keys(hits);
 const scheduleControl=s.stage==='schedule'?one(hits.send_later?.control):null;
 const scheduleRoot=scheduleControl?.closest('main,[role=main],form,[role=tabpanel]')||document;
 const scheduleLoading=s.stage==='schedule'&&(
   !!scheduleControl?.closest('[aria-busy=true]')||
   list(scheduleRoot,'[aria-busy=true],[role=progressbar]:not([aria-valuenow]),progress:not([value]),mat-spinner,mat-progress-spinner[mode=indeterminate]').length>0||
   list(scheduleRoot,'[role=status],[aria-live]').some(node=>/^loading(?: schedule)?[.\u2026]*$/i.test(campaignText(node.innerText))));
 const visibleStage={
   setup:(s.setup_anchor||['campaign_name','bot_name']).every(key=>boundFields.includes(key)),
   audience:boundFields.includes('audience_type'),
   content:boundFields.includes('template_name'),
   schedule:boundFields.includes('send_later'),
   preview:(!!finalHeading&&!!finalRoot||nameAnchored)&&stopAction&&!actions.some(n=>actionLabel(n)==='save and preview')
 }[s.stage]===true;
 // Preview page readiness apart from identity: the final action is rendered and Save and Preview is gone. It says
 // nothing about which campaign is shown or what its rows display (identity and fields are separate predicates).
 const previewReady=s.stage==='preview'?stopAction&&!actions.some(n=>actionLabel(n)==='save and preview'):null;
 return {visible_stage:visibleStage,fields:hits,summary:summaryMatches,preview:previewRows,preview_diagnostics:previewDiagnostics,
   preview_ready:previewReady,
   advance:advance?cssPath(advance):null,schedule_loading:scheduleLoading,duplicate,validation_count:errors.length,message_populated:messagePopulated,ttl:ttlValue,ttl_state:ttlState,summary_rows:summaryRows,
   summary_status:summaryStatus,switch_diagnostics:switchDiagnostics,ga_diagnostics:{anchors:gaAnchors.length,nearby_switches:gaNearby.size,
     card_count:ga?.card_count??0, advanced_collapsed:ga?.advanced.collapsed_count??0},
   ga_expand:ga?.advanced.toggle?cssPath(ga.advanced.toggle):null,
   ga_section:gaAnchors.length===1?cssPath(gaAnchors[0]):null,
   rcs_update_banner:{count:scopedRcsBanners.size,root:rcsBanner?cssPath(rcsBanner):null,
     close:bannerClose?cssPath(bannerClose):null},
   popup:{count:leaf(recoveryOverlays).length,root:overlay?cssPath(overlay):null,
     dismiss:popupDismiss?cssPath(popupDismiss):null,backdrop:popupBackdrop?cssPath(popupBackdrop):null,
     escape_owned:!!overlay&&overlay.contains(document.activeElement)&&
       !document.activeElement.matches('input,textarea,select,[contenteditable=true]')},
   viewport:{width:innerWidth,height:innerHeight}};
})(SETTINGS)'''
