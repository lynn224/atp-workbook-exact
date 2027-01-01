function atpConfirm(message){
 return new Promise(resolve=>{
  const bg=document.createElement('div');
  bg.className='atp-confirm-backdrop';
  bg.innerHTML=`<div class="atp-confirm-box" role="dialog" aria-modal="true"><p>${esc(message)}</p><div class="atp-confirm-actions"><button type="button" class="button button-quiet" data-c-no>Batal</button><button type="button" class="button button-primary" data-c-yes>Hapus</button></div></div>`;
  const close=val=>{bg.remove();resolve(val);};
  bg.querySelector('[data-c-no]').addEventListener('click',()=>close(false));
  bg.querySelector('[data-c-yes]').addEventListener('click',()=>close(true));
  bg.addEventListener('click',e=>{if(e.target===bg)close(false);});
  document.body.appendChild(bg);
 });
}
const WORKFLOWS = [
  {id:'pole',name:'Pole',desc:'Kelompokkan foto berdasarkan nomor dan ukuran tiang.',spec:{groups:[],caption_mode:'YES',max_slots_per_sheet:8}},
  {id:'fdt',name:'FDT',desc:'Masukkan jumlah total foto FDT.',spec:{codes:['2'],photo_counts_by_code:{'2':0},max_slots_per_sheet:8}},
  {id:'fat_line',name:'FAT Line',desc:'Masukkan kode line FAT dan kuota foto masing-masing.',spec:{codes:['A'],photo_counts_by_code:{A:0},max_slots_per_sheet:8}},
  {id:'before_splitter',name:'Before Splitter',desc:'Dokumentasi sebelum splitter.',spec:{prefix:'',start_sheet_number:1,sheet_numbers:[],max_slots_per_sheet:8}},
  {id:'after_splitter',name:'After Splitter',desc:'Dokumentasi sesudah splitter beserta caption port.',spec:{prefix:'',start_sheet_number:1,sheet_numbers:[],max_slots_per_sheet:8,captions:[],update_captions:true}},
  {id:'opm_fat',name:'OPM FAT',desc:'Dokumentasi hasil pengukuran OPM FAT.',spec:{line_groups:[{code:'A',photo_count:0}],start_sheet_number:1,sheet_numbers:[],max_slots_per_sheet:8,captions:[],update_captions:true}},
  {id:'punchlist',name:'Punchlist',desc:'Dokumentasi jenis pekerjaan punchlist.',spec:{work_types:['repair pole'],start_sheet_number:1,sheet_numbers:[],max_slots_per_sheet:8}}
];
let defaults=null,schema=null;
const inventoryResults={},inventoryCorrections={},selectedFiles={};
let poleTemplateOptions=[],defaultPoleTemplateOptions=[];
const nativeFetch=window.fetch.bind(window);
window.fetch=(input,init={})=>{const headers=new Headers(init.headers||{});const token=sessionStorage.getItem('wg_access_token');if(token)headers.set('Authorization',`Bearer ${token}`);return nativeFetch(input,{...init,headers});};
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clone=o=>JSON.parse(JSON.stringify(o));
const parseLines=s=>s.split(/[\n,;\t]+/).map(x=>x.trim()).filter(Boolean);
function field(label,id,value,type='text',placeholder=''){return `<label class="field"><span>${label}</span><input id="${id}" type="${type}" value="${esc(value)}" placeholder="${esc(placeholder)}"></label>`;}
function rowList(rows,kind,placeholder){
 return `<div class="rows" data-rows="${kind}">${rows.map((r,i)=>`<div class="data-row ${kind==='captions'||kind==='work_types'?'single':''}"><input data-row-value="${kind}" value="${esc(r.value??r.code??r.group_code??r)}" placeholder="${placeholder}">${kind==='captions'||kind==='work_types'?'':`<input data-row-count="${kind}" type="number" min="0" step="1" value="${esc(r.count??r.photo_count??0)}" placeholder="Jumlah foto">`}<button type="button" class="remove-row" aria-label="Hapus baris">×</button></div>`).join('')}</div><button type="button" class="add-row" data-add="${kind}">＋ Tambah baris</button>`;
}
function fatCodeRow(value='',count=0){
 const code=String(value||'').toUpperCase(), standard=['A','B','C','D','E'];
 const selected=standard.includes(code)?code:(code?'CUSTOM':'');
 return `<div class="data-row fat-code-row"><select data-fat-code aria-label="Kode FAT Line"><option value="">Pilih kode</option>${standard.map(x=>`<option value="${x}" ${selected===x?'selected':''}>${x}</option>`).join('')}<option value="CUSTOM" ${selected==='CUSTOM'?'selected':''}>Custom</option></select><input data-fat-custom value="${selected==='CUSTOM'?esc(code):''}" placeholder="Kode huruf custom" ${selected==='CUSTOM'?'':'hidden'}><input data-row-count="fat_codes" type="number" min="0" step="1" value="${Number(count)||0}" placeholder="Jumlah foto"><button type="button" class="remove-row" aria-label="Hapus baris">×</button></div>`;
}
function fatInventoryCounts(result=inventoryResults.fat_line){
 const counts={};
 for(const item of (result?.items||[])){
  const code=String(item.group_code||'').trim().toUpperCase();
  if(!code)continue;
  counts[code]=(counts[code]||0)+1;
 }
 return counts;
}
function readFatRows(){
 const counts=fatInventoryCounts();
 // The confirmed inventory is authoritative. The editable rows are a visual
 // summary only; stale/empty DOM values must never turn a populated inventory
 // into an empty quota object.
 if(Object.keys(counts).length)return Object.entries(counts).sort(([a],[b])=>a.localeCompare(b)).map(([value,count])=>({value,count}));
 const holder=document.querySelector('[data-rows="fat_codes"]');
 return [...(holder?.querySelectorAll('[data-fat-code]')||[])].map(row=>({value:row.value==='CUSTOM'?row.querySelector('[data-fat-custom]')?.value.trim().toUpperCase():row.value,count:Number(row.querySelector('[data-row-count="fat_codes"]')?.value||0)})).filter(x=>x.value);
}
function fatInventoryCodeControl(item){
 const code=String(item.group_code||'').toUpperCase(), standard=['A','B','C','D','E'], selected=standard.includes(code)?code:(code?'CUSTOM':'');
 return `<label class="photo-field"><span>Kode FAT Line</span><select class="inv-input" data-fat-inv-code data-original="${esc(code)}"><option value="">Belum ditentukan</option>${standard.map(x=>`<option value="${x}" ${selected===x?'selected':''}>${x}</option>`).join('')}<option value="CUSTOM" ${selected==='CUSTOM'?'selected':''}>Custom</option></select><input class="inv-input" data-fat-inv-custom value="${selected==='CUSTOM'?esc(code):''}" placeholder="Kode huruf custom" ${selected==='CUSTOM'?'':'hidden'}></label>`;
}
function derivePoleSizeUi(number){const n=String(number||'').trim();return /^\d{2}$/.test(n)?`${n[0]}/${n[1]}`:'';}
function poleRows(groups){
 const rows=groups.map(g=>{const number=(String(g.group_code||'').match(/(\d{1,4})$/)||[])[1]||'';const category=/EXT/i.test(String(g.group_code||''))?'EXT':'NEW';const size=g.physical_size||derivePoleSizeUi(number);return `<div class="row-item pole-row" data-pole-row><input data-pole-number type="number" min="0" max="9999" step="1" inputmode="numeric" value="${esc(number)}" placeholder="Nomor tiang" aria-label="Nomor Pole" title="Nomor Pole hanya angka bulat 1–4 digit"><select data-pole-category aria-label="Kategori Pole"><option value="NEW" ${category==='NEW'?'selected':''}>NEW</option><option value="EXT" ${category==='EXT'?'selected':''}>EXT</option></select><input data-pole-size data-auto-size="${g.physical_size?'0':'1'}" value="${esc(size)}" placeholder="Ukuran, mis. 7/2.5&quot;" inputmode="decimal" aria-label="Ukuran fisik Pole"><input data-pole-count type="number" min="0" value="${g.photo_count}" placeholder="Jumlah foto" aria-label="Jumlah foto"><button type="button" data-remove-pole aria-label="Hapus grup">×</button></div>`;});
 return `<div class="row-list" id="poleGroupRows">${rows.join('')}</div><button type="button" class="button button-quiet" data-add-pole>Tambah kelompok Pole</button>`;
}
function workflowForm(w){
 const s=w.spec;
 if(w.id==='pole')return `<div class="workflow-form"><div class="subpanel"><div class="subpanel-head"><b>Tipe Pole & jumlah foto</b><small>Tambahkan satu baris untuk setiap tipe</small></div>${poleRows(s.groups)}<p class="help-text pole-help">NEW dan EXT adalah kelompok berbeda. Nomor Pole dan ukuran fisik adalah dua isian terpisah. Ukuran dua digit dapat diisi sebagai nilai awal, lalu diperiksa atau diubah manual. Nomor selain dua digit memerlukan ukuran manual. Semua worksheet menggunakan layout sheet template.</p><div class="inline-fields two" style="margin-top:12px"><label class="field"><span>Caption Pole</span><select id="pole-caption"><option value="YES">YES</option><option value="NO">NO</option></select></label></div></div></div>`;
 if(w.id==='fdt')return `<div class="workflow-form"><div class="subpanel"><div class="subpanel-head"><b>Jumlah foto FDT</b><small>Jumlah dihitung otomatis dari foto yang berhasil diperiksa.</small></div><div class="fdt-auto-count" id="fdt-auto-count">Belum ada foto diperiksa.</div></div></div>`;
 if(w.id==='fat_line')return `<div class="workflow-form"><div class="subpanel"><div class="subpanel-head"><b>Kode FAT Line & jumlah foto</b><small>Isi jumlah foto untuk setiap kode line.</small></div><div class="rows" data-rows="fat_codes">${s.codes.map(c=>fatCodeRow(c,s.photo_counts_by_code[c]??0)).join('')}</div><button type="button" class="add-row" data-add="fat_codes">＋ Tambah kode</button><p class="help-text">Kode standar A–E. Pilih Custom untuk kode huruf lain. Foto dinyatakan lengkap setelah kode FAT Line dan status TERBUKA/TERTUTUP ditentukan.</p></div></div>`;
 if(w.id==='before_splitter')return `<div class="workflow-form"><div class="subpanel"><div class="inline-fields">${field('Prefix (opsional)','before-prefix',s.prefix,'text','')}</div><p class="help-text">Penomoran sheet dilakukan otomatis berurutan.</p></div></div>`;
 if(w.id==='after_splitter')return `<div class="workflow-form"><div class="subpanel"><div class="inline-fields">${field('Prefix (opsional)','after-prefix',s.prefix,'text','')}</div><label class="field" style="margin-top:12px"><span>Caption port (satu caption per baris)</span><textarea class="caption-area" id="after-captions" placeholder="-12.56&#10;-12.70&#10;-12.85">${esc(s.captions.join('\n'))}</textarea><input type="file" accept=".txt,.csv" data-caption-import="after_splitter"><small>Impor caption TXT/CSV. Baris kosong dipertahankan.</small></label><label class="checkline" style="margin-top:9px"><input id="after-update" type="checkbox" checked> Perbarui caption pada template</label><label class="checkline"><input id="after-use-atp" type="checkbox"> Gunakan nilai Feeder/Subfeeder dari Dokumen ATP</label></div></div>`;
 if(w.id==='opm_fat')return `<div class="workflow-form"><div class="subpanel"><div class="subpanel-head"><b>Line OPM FAT & jumlah foto</b><small>Tambahkan setiap Line beserta kuota fotonya.</small></div>${rowList((s.line_groups||[{code:'A',photo_count:0}]).map(x=>({value:x.code,count:x.photo_count})),'opm_lines','Kode Line, contoh: A')}<label class="field" style="margin-top:12px"><span>Caption pengukuran (satu caption per baris)</span><textarea class="caption-area" id="opm-captions" placeholder="-12.56&#10;-12.70&#10;-12.85">${esc((s.captions||[]).join('\n'))}</textarea><input type="file" accept=".txt,.csv" data-caption-import="opm_fat"><small>Impor caption TXT/CSV. Baris kosong dipertahankan.</small></label><label class="checkline" style="margin-top:9px"><input id="opm-update" type="checkbox" checked> Perbarui caption pada template</label><label class="checkline"><input id="opm-use-atp" type="checkbox"> Gunakan nilai Distribution dari Dokumen ATP</label><div data-opm-atp-preview hidden></div></div></div>`;
 return `<div class="workflow-form"><div class="subpanel"><div class="subpanel-head"><b>Jenis pekerjaan</b><small>Tambahkan jenis pekerjaan yang didokumentasikan</small></div>${rowList(s.work_types.map(x=>({value:x})),'work_types','Contoh: repair pole')}<p class="help-text">Penomoran sheet dibuat otomatis berurutan.</p></div></div>`;
}
function setWorkflowExpanded(id,expanded){
 const content=$(`content-${id}`),button=document.querySelector(`[data-collapse="${id}"]`);
 if(content)content.hidden=!expanded;
 if(button){button.textContent=expanded?'Tutup pengaturan':'Buka pengaturan';button.setAttribute('aria-expanded',String(!!expanded));}
 try{const state=JSON.parse(localStorage.getItem('wg_workflow_expanded')||'{}');state[id]=!!expanded;localStorage.setItem('wg_workflow_expanded',JSON.stringify(state));}catch{}
}
function renderWorkflows(){
 $('workflowList').innerHTML=WORKFLOWS.map((w,i)=>`<article class="workflow-card" id="card-${w.id}">
  <div class="workflow-top"><div class="workflow-title"><span class="workflow-index">${String(i+1).padStart(2,'0')}</span><input class="workflow-toggle" type="checkbox" id="enabled-${w.id}"><div><div class="workflow-name">${w.name}</div><div class="workflow-desc">${w.desc}</div></div></div><div class="workflow-actions"><button type="button" class="card-collapse-toggle" data-collapse="${w.id}" aria-expanded="false">Buka pengaturan</button><div class="order-controls"><button type="button" class="move-up" aria-label="Pindah workflow ke atas">Naik</button><button type="button" class="move-down" aria-label="Pindah workflow ke bawah">Turun</button></div></div></div>
  <div class="workflow-content" id="content-${w.id}" hidden><div class="workflow-grid"><div>${workflowForm(w)}</div><div class="file-drop"><label for="files-${w.id}">Foto / ZIP untuk ${w.name}</label><input type="file" id="files-${w.id}" multiple accept=".zip,.jpg,.jpeg,.png,.bmp,.gif,.tif,.tiff,.webp"><div class="file-info" id="file-info-${w.id}">Pilih satu atau beberapa ZIP/gambar. Nama file asli dipertahankan saat upload.</div><button type="button" class="button button-quiet inventory-button" data-inventory="${w.id}">Periksa foto</button><div class="inventory-live-progress" id="inventory-live-progress-${w.id}" hidden><div><b data-inventory-progress-label>Menyiapkan pemeriksaan</b><strong data-inventory-progress-percent>0%</strong></div><div class="inventory-live-track"><i data-inventory-progress-bar></i></div><small data-inventory-progress-detail></small></div></div></div><div class="inventory-review" id="inventory-${w.id}" hidden></div></div><div class="workflow-progress" id="workflow-progress-${w.id}" hidden><div class="workflow-progress-meta"><b data-progress-title>Tidak digunakan</b><span data-progress-percent>—</span></div><div class="workflow-progress-track"><i data-progress-bar></i></div><small data-progress-message>Workflow ini tidak diproses pada Generate ini.</small></div></article>`).join('');
 WORKFLOWS.forEach(w=>{
  $(`enabled-${w.id}`).addEventListener('change',e=>{const on=e.target.checked;$(`card-${w.id}`).classList.toggle('is-enabled',on);if(on) setWorkflowExpanded(w.id,true);else setWorkflowExpanded(w.id,false);updatePreflight();});
  $(`files-${w.id}`).addEventListener('change',async e=>{delete inventoryResults[w.id];delete inventoryCorrections[w.id];const saved=JSON.parse(localStorage.getItem('wg_inventory_sessions')||'{}');delete saved[w.id];localStorage.setItem('wg_inventory_sessions',JSON.stringify(saved));$(`inventory-${w.id}`).hidden=true;await prepareWorkflowFiles(w.id,[...e.target.files]);});
 });
 $('workflowList').addEventListener('change',e=>{const fat=e.target.closest('[data-fat-code]');if(fat){const custom=fat.parentElement.querySelector('[data-fat-custom]');if(custom){custom.hidden=fat.value!=='CUSTOM';if(fat.value!=='CUSTOM')custom.value='';}updatePreflight();return;}const inv=e.target.closest('[data-fat-inv-code]');if(inv){const custom=inv.parentElement.querySelector('[data-fat-inv-custom]');if(custom){custom.hidden=inv.value!=='CUSTOM';if(inv.value!=='CUSTOM')custom.value='';}updatePreflight();return;}const bulk=e.target.closest('[data-bulk-fat-code]');if(bulk){const custom=bulk.parentElement.querySelector('[data-bulk-fat-custom]');if(custom){custom.hidden=bulk.value!=='CUSTOM';if(bulk.value!=='CUSTOM')custom.value='';}}updatePreflight();});
 $('workflowList').addEventListener('input',e=>{if(e.target.matches('[data-fat-inv-custom],[data-inv-field]'))updatePreflight();});
$('workflowList').addEventListener('input',e=>{const numberInput=e.target.closest('[data-pole-number]');if(numberInput){const sizeInput=numberInput.closest('[data-pole-row]').querySelector('[data-pole-size]');if(sizeInput.dataset.autoSize==='1'){const n=numberInput.value.trim();sizeInput.value=derivePoleSizeUi(n);}}});
 $('workflowList').addEventListener('input',e=>{const sizeInput=e.target.closest('[data-pole-size]');if(sizeInput)sizeInput.dataset.autoSize='0';});
 $('workflowList').addEventListener('click',e=>{
  const collapse=e.target.closest('[data-collapse]');if(collapse){const id=collapse.dataset.collapse;setWorkflowExpanded(id,$(`content-${id}`).hidden);return;}
  const addPole=e.target.closest('[data-add-pole]');if(addPole){const holder=$('poleGroupRows');const row=document.createElement('div');row.className='row-item pole-row';row.dataset.poleRow='';row.innerHTML=`<input data-pole-number type="number" min="0" max="9999" step="1" inputmode="numeric" placeholder="Nomor tiang" aria-label="Nomor Pole" title="Nomor Pole hanya angka bulat 1–4 digit"><select data-pole-category aria-label="Kategori Pole"><option value="NEW">NEW</option><option value="EXT">EXT</option></select><input data-pole-size data-auto-size="1" placeholder="Ukuran, mis. 7/2.5&quot;" inputmode="decimal" aria-label="Ukuran fisik Pole"><input data-pole-count type="number" min="0" value="0" aria-label="Jumlah foto"><button type="button" data-remove-pole aria-label="Hapus grup">×</button>`;holder.appendChild(row);return;}const removePole=e.target.closest('[data-remove-pole]');if(removePole){removePole.closest('[data-pole-row]').remove();return;}const inventoryButton=e.target.closest('[data-inventory]');if(inventoryButton){runInventory(inventoryButton.dataset.inventory).catch(error=>status(`Pemeriksaan foto gagal: ${error?.message||error}`,'error'));return;}
  const applyButton=e.target.closest('[data-apply-inventory]');if(applyButton){applyButton.disabled=true;const previous=applyButton.textContent;applyButton.textContent='Menyimpan…';applyInventoryCorrections(applyButton.dataset.applyInventory).catch(error=>status(`Perubahan belum tersimpan: ${error?.message||error}`,'error')).finally(()=>{applyButton.disabled=false;applyButton.textContent=previous;});return;}
  const add=e.target.closest('[data-add]');if(add){const kind=add.dataset.add;const container=add.previousElementSibling;if(kind==='fat_codes'){container.insertAdjacentHTML('beforeend',fatCodeRow('',0));return;}const single=kind==='captions'||kind==='work_types';const row=document.createElement('div');row.className=`data-row ${single?'single':''}`;row.innerHTML=`<input data-row-value="${kind}" placeholder="${kind==='opm_lines'?'Kode Line OPM':'Jenis pekerjaan'}">${single?'':'<input data-row-count="'+kind+'" type="number" min="0" step="1" value="0" placeholder="Jumlah foto">'}<button type="button" class="remove-row" aria-label="Hapus baris">×</button>`;container.appendChild(row);return;}
  const remove=e.target.closest('.remove-row');if(remove){remove.closest('.data-row').remove();return;}
  const up=e.target.closest('.move-up'),down=e.target.closest('.move-down');if(up||down){const card=e.target.closest('.workflow-card');if(up&&card.previousElementSibling)card.parentNode.insertBefore(card,card.previousElementSibling);if(down&&card.nextElementSibling)card.parentNode.insertBefore(card.nextElementSibling,card);updatePreflight();}
 });
}
function rows(kind){return [...document.querySelectorAll(`[data-row-value="${kind}"]`)].map(input=>({value:input.value.trim(),count:Number(input.parentElement.querySelector(`[data-row-count="${kind}"]`)?.value||0)})).filter(x=>x.value);}
function readSpec(w){
 const get=id=>$(id)?.value??'';
 const capacity=Number(document.querySelector('[data-config="max_slots_per_sheet"]')?.value||8);
 const num=(id,def=0)=>{const n=Number(get(id));return Number.isFinite(n)?n:def;};
 const list=id=>parseLines(get(id));
 switch(w.id){
  case 'pole':return {groups:[...document.querySelectorAll('[data-pole-row]')].map(row=>{const number=row.querySelector('[data-pole-number]').value.trim(),category=row.querySelector('[data-pole-category]').value;return {group_code:`${category==='EXT'?'EXT POLE':'POLE'} ${number}`,physical_size:row.querySelector('[data-pole-size]').value.trim(),photo_count:Number(row.querySelector('[data-pole-count]').value||0)};}),caption_mode:get('pole-caption')||'YES'};
  case 'fdt':{const count=Number(inventoryResults.fdt?.total_photos||0);return {codes:['FDT'],photo_counts_by_code:{FDT:count}};}
  case 'fat_line':{const r=readFatRows();return {codes:r.map(x=>x.value),photo_counts_by_code:Object.fromEntries(r.map(x=>[x.value,x.count]))};}
  case 'before_splitter':return {prefix:get('before-prefix'),start_sheet_number:1,sheet_numbers:[]};
  case 'after_splitter':return {prefix:get('after-prefix'),start_sheet_number:1,sheet_numbers:[],captions:get('after-captions').split(/\r?\n/).map(x=>x.trim()),update_captions:$('after-update').checked};
  case 'opm_fat':{const line_groups=rows('opm_lines').map(x=>({code:x.value.toUpperCase(),photo_count:x.count}));return {line_groups,start_sheet_number:1,sheet_numbers:[],captions:get('opm-captions').split(/\r?\n/).map(x=>x.trim()),update_captions:$('opm-update').checked};}
  case 'punchlist':return {work_types:rows('work_types').map(x=>x.value),start_sheet_number:1,sheet_numbers:[]};
 }
}
function readIdentity(){return {region:$('region').value.trim(),olt_name:$('olt_name').value.trim(),cluster_name:$('cluster_name').value.trim(),cluster_id:$('cluster_id').value.trim(),detected_from_workbook:false,detection_sources:{}};}
function readConfiguration(){
 const values={};document.querySelectorAll('[data-config]').forEach(el=>{const key=el.dataset.config,old=defaults.values[key];values[key]=typeof old==='number'?(el.step==='any'?Number(el.value):parseInt(el.value,10)):el.value;});
 return {schema_version:1,values,site_identity:readIdentity(),workflow_order:[...$('workflowList').children].map(x=>x.id.replace('card-','')),workflow_enabled:Object.fromEntries(WORKFLOWS.map(w=>[w.id,$(`enabled-${w.id}`).checked])),source_profile_ids:{}};
}
function buildManifest(){
 const jobs=[];for(const w of WORKFLOWS){if(!$(`enabled-${w.id}`).checked)continue;let spec=readSpec(w);
 spec.max_slots_per_sheet=Number(document.querySelector('[data-config="max_slots_per_sheet"]')?.value||8);validateSpec(w,spec);jobs.push({workflow:w.id,spec});}
 if(!jobs.length)throw new Error('Aktifkan minimal satu workflow.');
 return {project_name:$('project_name').value.trim(),site_identity:readIdentity(),configuration:readConfiguration(),jobs,inventory_corrections:clone(inventoryCorrections),inventory_sessions:Object.fromEntries(jobs.map(job=>[job.workflow,inventoryResults[job.workflow]?.session_id]).filter(([,id])=>id)),caption_sources:{after_splitter:$('after-use-atp')?.checked?'dokumen_atp':'manual',opm_fat:$('opm-use-atp')?.checked?'dokumen_atp':'manual'},precompressed_files:jobs.flatMap(job=>[...(selectedFiles[job.workflow]||[]).flatMap((item,index)=>{const prefix=`${String(index+1).padStart(5,'0')}_${item.file.name}`;return [...(item.precompressed?[`${job.workflow}::${prefix}`]:[]),...(item.precompressedPaths||[]).map(path=>`${job.workflow}::${prefix}/${path}`)];}),...(inventoryResults[job.workflow]?.precompressed_files||[])])};
}
function validateSpec(w,s){
 const positive=(v,label,allowZero=false)=>{if(!Number.isInteger(v)||(allowZero?v<0:v<1))throw new Error(`${w.name}: ${label} harus berupa angka ${allowZero?'0 atau lebih':'minimal 1'}.`);};
 positive(s.max_slots_per_sheet,'Slot per sheet');
 if(w.id==='pole'){if(!s.groups.length)throw new Error('Pole: tambahkan minimal satu tipe Pole.');const seen=new Set();s.groups.forEach(g=>{if(!g.group_code)throw new Error('Pole: identitas grup tidak boleh kosong.');if(!/^\d{1,4}$/.test(g.group_code.replace(/^(?:NEW |EXT )?POLE /,'')))throw new Error(`Nomor Pole tidak valid: ${g.group_code}. Isi nomor tiang dengan angka bulat saja; ukuran seperti 7/2.5" diisi pada kolom Ukuran fisik.`);
if(!g.physical_size)throw new Error(`Pole ${g.group_code}: nomor ini memerlukan ukuran fisik manual (contoh 9/3 atau 7/2,5).`);positive(g.photo_count,'Jumlah foto',true);const key=normalizePoleUiCode(g.group_code);if(seen.has(key))throw new Error(`Kelompok Pole ${key} terduplikasi.`);seen.add(key);});const inventory=inventoryResults.pole;if(inventory){const requested=s.groups.reduce((n,g)=>n+g.photo_count,0);if(requested!==inventory.total_photos)throw new Error(`Total kuota Pole (${requested}) harus sama dengan total foto yang dipilih (${inventory.total_photos}).`);}}
 if(w.id==='fdt'){positive(s.photo_counts_by_code.FDT,'Total foto FDT',true);}
 if(w.id==='fat_line'){if(!s.codes.length)throw new Error('FAT Line: tidak ada kode yang terbaca dari inventaris. Periksa kembali penetapan foto.');const seen=new Set();s.codes.forEach(c=>{if(!/^[A-Z]+$/i.test(c.trim()))throw new Error(`Kode FAT Line ${c} harus berupa huruf saja (A–E atau Custom).`);if(seen.has(c.toUpperCase()))throw new Error(`Kode FAT Line ${c} duplikat.`);seen.add(c.toUpperCase());positive(s.photo_counts_by_code[c],`Jumlah foto kode ${c}`,true);});const inv=inventoryResults.fat_line;if(inv){const actual=fatInventoryCounts(inv);const expected=Object.fromEntries(s.codes.map(c=>[String(c).trim().toUpperCase(),Number(s.photo_counts_by_code[c]??s.photo_counts_by_code[String(c).trim().toUpperCase()]??0)]).filter(([,n])=>n>0));if(JSON.stringify(Object.entries(actual).sort())!==JSON.stringify(Object.entries(expected).sort()))throw new Error(`Kuota FAT Line tidak sesuai inventaris. Jumlah pada daftar foto: ${JSON.stringify(actual)}; kuota terhitung dari inventaris: ${JSON.stringify(expected)}.`);}}
 if(w.id==='before_splitter'||w.id==='after_splitter'||w.id==='opm_fat')positive(s.start_sheet_number,'Penomoran otomatis');
 if(w.id==='opm_fat'){if(!s.line_groups.length)throw new Error('OPM FAT: tambahkan minimal satu Line.');const seen=new Set();for(const g of s.line_groups){if(!/^[A-Z0-9_-]{1,24}$/.test(g.code))throw new Error(`Kode OPM FAT tidak valid: ${g.code}`);if(seen.has(g.code))throw new Error(`Kode OPM FAT ${g.code} duplikat.`);seen.add(g.code);positive(g.photo_count,`Jumlah foto Line ${g.code}`,true);}const inv=inventoryResults.opm_fat;if(inv){const actual={};for(const item of inv.items||[]){const code=String(item.group_code||'').toUpperCase();actual[code]=(actual[code]||0)+1;}const expected=Object.fromEntries(s.line_groups.map(g=>[g.code,g.photo_count]).filter(([,n])=>n>0));if(JSON.stringify(Object.entries(actual).sort())!==JSON.stringify(Object.entries(expected).sort()))throw new Error(`Kuota OPM FAT tidak sesuai inventaris. Jumlah pada daftar foto: ${JSON.stringify(actual)}; kuota: ${JSON.stringify(expected)}.`);}}
 if(w.id==='punchlist'&&!s.work_types.length)throw new Error('Punchlist: tambahkan minimal satu jenis pekerjaan.');
}
function inventoryCorrectionValues(workflow){
 const root=$(`inventory-${workflow}`);const corrections={};
 root.querySelectorAll('[data-inv-row]').forEach(row=>{
  const path=row.dataset.invRow,change={};
  row.querySelectorAll('[data-inv-field]').forEach(input=>{
   const key=input.dataset.invField,raw=input.value.trim(),original=input.dataset.original??'';
   if(key==='order'){if(raw&&raw!==original){const n=Number(raw);if(Number.isInteger(n)&&n>0)change[key]=n;}}
   else if(raw!==original){change[key]=raw||null;}
  });
  const fatSelect=typeof row.querySelector==='function'?row.querySelector('[data-fat-inv-code]'):null;if(fatSelect){const chosen=fatSelect.value==='CUSTOM'?row.querySelector('[data-fat-inv-custom]')?.value.trim().toUpperCase():fatSelect.value;const original=fatSelect.dataset.original||'';if(chosen!==original)change.group_code=chosen||null;}
  if(Object.keys(change).length)corrections[path]=change;
 });
 return corrections;
}
function hasUnsavedInventoryChanges(workflow){
 return Object.keys(inventoryCorrectionValues(workflow)).length>0;
}
async function compressStandaloneImage(file){
 const ext=file.name.toLowerCase().split('.').pop();
 if(!['jpg','jpeg','png'].includes(ext)||!file.type.startsWith('image/'))return {file,precompressed:false};
 if(!('createImageBitmap' in window))return {file,precompressed:false};
 let bitmap;
 try{bitmap=await createImageBitmap(file);}catch{return {file,precompressed:false};}
 try{
  const scale=Math.min(1,1200/Math.max(bitmap.width,bitmap.height));const width=Math.max(1,Math.round(bitmap.width*scale)),height=Math.max(1,Math.round(bitmap.height*scale));
  const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;const ctx=canvas.getContext('2d',{alpha:ext==='png'});ctx.drawImage(bitmap,0,0,width,height);
  const mime=ext==='png'?'image/png':'image/jpeg';const blob=await new Promise(resolve=>canvas.toBlob(resolve,mime,mime==='image/jpeg'?0.60:undefined));
  if(!blob||blob.size>=file.size)return {file,precompressed:false};
  const compressed=new File([blob],file.name,{type:mime,lastModified:file.lastModified});
  return {file:compressed,precompressed:true,originalSize:file.size};
 }catch{return {file,precompressed:false};}finally{bitmap.close?.();}
}
const CRC_TABLE=(()=>{const table=new Uint32Array(256);for(let n=0;n<256;n++){let c=n;for(let k=0;k<8;k++)c=(c&1)?(0xedb88320^(c>>>1)):(c>>>1);table[n]=c>>>0;}return table;})();
function crc32(bytes){let c=0xffffffff;for(const b of bytes)c=CRC_TABLE[(c^b)&255]^(c>>>8);return (c^0xffffffff)>>>0;}
function concatBytes(parts){const size=parts.reduce((n,p)=>n+p.length,0),out=new Uint8Array(size);let offset=0;for(const p of parts){out.set(p,offset);offset+=p.length;}return out;}
function u16(view,offset,value){view.setUint16(offset,value,true);}function u32(view,offset,value){view.setUint32(offset,value>>>0,true);}
async function inflateZipRaw(bytes){if(!('DecompressionStream' in window))throw new Error('Browser tidak mendukung ekstraksi ZIP deflate.');const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'));return new Uint8Array(await new Response(stream).arrayBuffer());}
async function compressImageBytes(bytes,name){
 const ext=name.toLowerCase().split('.').pop();if(!['jpg','jpeg','png'].includes(ext))return null;
 const mime=ext==='png'?'image/png':'image/jpeg';let bitmap;try{bitmap=await createImageBitmap(new Blob([bytes],{type:mime}));}catch{return null;}
 try{const scale=Math.min(1,1200/Math.max(bitmap.width,bitmap.height)),w=Math.max(1,Math.round(bitmap.width*scale)),h=Math.max(1,Math.round(bitmap.height*scale));const canvas=document.createElement('canvas');canvas.width=w;canvas.height=h;canvas.getContext('2d',{alpha:ext==='png'}).drawImage(bitmap,0,0,w,h);const blob=await new Promise(resolve=>canvas.toBlob(resolve,mime,mime==='image/jpeg'?0.60:undefined));if(!blob)return null;const output=new Uint8Array(await blob.arrayBuffer());return output.length<bytes.length?output:null;}catch{return null;}finally{bitmap.close?.();}
}
async function compressZipPhotoEntries(file){
 if(file.size>200*1024*1024)return {file,precompressedPaths:[],warning:'ZIP lebih besar dari 200 MB; dilewatkan tanpa kompresi browser.'};
 try{
  const source=new Uint8Array(await file.arrayBuffer()),view=new DataView(source.buffer,source.byteOffset,source.byteLength);let eocd=-1;
  for(let i=Math.max(0,source.length-65557);i<=source.length-22;i++){if(view.getUint32(i,true)===0x06054b50)eocd=i;}
  if(eocd<0)throw new Error('Struktur ZIP tidak dikenali.');
  const disk=view.getUint16(eocd+4,true),cdDisk=view.getUint16(eocd+6,true),count=view.getUint16(eocd+10,true),cdSize=view.getUint32(eocd+12,true),cdOffset=view.getUint32(eocd+16,true);
  if(disk||cdDisk||count===0xffff||cdSize===0xffffffff||cdOffset===0xffffffff||count>5000)throw new Error('ZIP multi-disk/ZIP64/terlalu banyak entri tidak didukung untuk kompresi browser.');
  const entries=[];let pos=cdOffset,totalUncompressed=0;const decoder=new TextDecoder('utf-8',{fatal:true});
  for(let i=0;i<count;i++){
   if(view.getUint32(pos,true)!==0x02014b50)throw new Error('Central directory ZIP rusak.');
   const made=view.getUint16(pos+4,true),needed=view.getUint16(pos+6,true),flags=view.getUint16(pos+8,true),method=view.getUint16(pos+10,true),time=view.getUint16(pos+12,true),date=view.getUint16(pos+14,true),crc=view.getUint32(pos+16,true),compSize=view.getUint32(pos+20,true),uncompSize=view.getUint32(pos+24,true),nameLen=view.getUint16(pos+28,true),extraLen=view.getUint16(pos+30,true),commentLen=view.getUint16(pos+32,true),diskStart=view.getUint16(pos+34,true),intAttr=view.getUint16(pos+36,true),extAttr=view.getUint32(pos+38,true),localOffset=view.getUint32(pos+42,true);
   if((flags&1)||diskStart!==0||compSize===0xffffffff||uncompSize===0xffffffff||localOffset===0xffffffff)throw new Error('Entri ZIP terenkripsi atau ZIP64 tidak didukung.');
   const nameBytes=source.slice(pos+46,pos+46+nameLen);let name;
   try{name=(flags&0x800)?decoder.decode(nameBytes):Array.from(nameBytes).some(b=>b>127)?null:new TextDecoder('ascii').decode(nameBytes);}catch{name=null;}
   if(name===null)throw new Error('Nama file ZIP non-UTF8 tidak dapat diproses aman.');
   totalUncompressed+=uncompSize;if(totalUncompressed>1024*1024*1024)throw new Error('Ukuran ekstraksi ZIP melebihi 1 GB.');
   if(view.getUint32(localOffset,true)!==0x04034b50)throw new Error('Local ZIP header rusak.');
   const localNameLen=view.getUint16(localOffset+26,true),localExtraLen=view.getUint16(localOffset+28,true),dataOffset=localOffset+30+localNameLen+localExtraLen;
   const compressedData=source.slice(dataOffset,dataOffset+compSize);
   entries.push({made,needed,flags,time,date,method,crc,compSize,uncompSize,nameBytes,name,compressedData,intAttr,extAttr});
   pos+=46+nameLen+extraLen+commentLen;
  }
  const precompressedPaths=[];
  for(const entry of entries){
   if(entry.name.endsWith('/')||!(/\.(?:jpe?g|png)$/i).test(entry.name))continue;
   let raw;if(entry.method===0)raw=entry.compressedData;else if(entry.method===8)raw=await inflateZipRaw(entry.compressedData);else continue;
   const compressed=await compressImageBytes(raw,entry.name);
   if(compressed&&compressed.length<entry.compSize){entry.method=0;entry.compressedData=compressed;entry.compSize=compressed.length;entry.uncompSize=compressed.length;entry.crc=crc32(compressed);precompressedPaths.push(entry.name);}
  }
  const localParts=[],centralParts=[];let localOffset=0;
  for(const entry of entries){
   const flags=entry.flags&~0x0008;const local=new Uint8Array(30+entry.nameBytes.length);const lv=new DataView(local.buffer);u32(lv,0,0x04034b50);u16(lv,4,entry.needed);u16(lv,6,flags);u16(lv,8,entry.method);u16(lv,10,entry.time);u16(lv,12,entry.date);u32(lv,14,entry.crc);u32(lv,18,entry.compSize);u32(lv,22,entry.uncompSize);u16(lv,26,entry.nameBytes.length);u16(lv,28,0);local.set(entry.nameBytes,30);localParts.push(local,entry.compressedData);
   const central=new Uint8Array(46+entry.nameBytes.length);const cv=new DataView(central.buffer);u32(cv,0,0x02014b50);u16(cv,4,entry.made);u16(cv,6,entry.needed);u16(cv,8,flags);u16(cv,10,entry.method);u16(cv,12,entry.time);u16(cv,14,entry.date);u32(cv,16,entry.crc);u32(cv,20,entry.compSize);u32(cv,24,entry.uncompSize);u16(cv,28,entry.nameBytes.length);u16(cv,30,0);u16(cv,32,0);u16(cv,34,0);u16(cv,36,entry.intAttr);u32(cv,38,entry.extAttr);u32(cv,42,localOffset);central.set(entry.nameBytes,46);centralParts.push(central);localOffset+=local.length+entry.compressedData.length;
  }
  const centralBytes=concatBytes(centralParts),centralOffset=localOffset,eocdOut=new Uint8Array(22),ev=new DataView(eocdOut.buffer);u32(ev,0,0x06054b50);u16(ev,4,0);u16(ev,6,0);u16(ev,8,entries.length);u16(ev,10,entries.length);u32(ev,12,centralBytes.length);u32(ev,16,centralOffset);u16(ev,20,0);
  const rebuilt=concatBytes([...localParts,centralBytes,eocdOut]);return {file:precompressedPaths.length?new File([rebuilt],file.name,{type:'application/zip',lastModified:file.lastModified}):file,precompressedPaths,warning:null};
 }catch(error){return {file,precompressedPaths:[],warning:`ZIP tidak dikompres di browser (${error.message}); arsip asli tetap digunakan.`};}
}

async function prepareWorkflowFiles(workflow,files){
 const mode=$('compressionMode')?.value||'none';const prepared=[];let original=0,final=0,zipCount=0,compressed=0,zipCompressed=0;const warnings=[];
 for(const file of files){original+=file.size;let item={file,precompressed:false,precompressedPaths:[]};
  if(mode==='images'&&file.name.toLowerCase().endsWith('.zip')){zipCount++;const result=await compressZipPhotoEntries(file);item={file:result.file,precompressed:false,precompressedPaths:result.precompressedPaths};if(result.warning)warnings.push(result.warning);zipCompressed+=result.precompressedPaths.length;}
  else if(mode==='images')item=await compressStandaloneImage(file);
  prepared.push(item);final+=item.file.size;if(item.precompressed)compressed++;
 }
 selectedFiles[workflow]=prepared;const savings=original?Math.max(0,Math.round((original-final)/original*100)):0;
 $(`file-info-${workflow}`).textContent=`${files.length} berkas · ${(original/1048576).toFixed(2)} MB`;
 if($('compressionStatus'))$('compressionStatus').textContent=mode==='none'?'Foto asli dipertahankan.':`${compressed} foto satuan dan ${zipCompressed} foto di dalam ZIP berhasil dikompres. PNG mempertahankan transparansi; ZIP tidak didukung/terlalu besar akan tetap asli. Foto browser-precompressed dilewatkan tanpa re-encode oleh Core.${warnings.length?' '+warnings.join(' '):''}`;
 updatePreflight();
}

function syncFatQuotaFromInventory(result){
 if(!result||!Array.isArray(result.items))return;
 const counts={};let unassigned=0;
 for(const item of result.items){const code=String(item.group_code||'').trim().toUpperCase();if(!code){unassigned++;continue;}if(!/^[A-Z]+$/.test(code))continue;counts[code]=(counts[code]||0)+1;}
 const holder=document.querySelector('[data-rows="fat_codes"]');
 if(holder&&Object.keys(counts).length){
  holder.innerHTML=Object.entries(counts).sort(([a],[b])=>a.localeCompare(b)).map(([code,count])=>fatCodeRow(code,count)).join('');
  holder.dataset.inventoryDerived='true';
 }
 if(unassigned){status(`${unassigned} foto FAT Line belum memiliki kode. Lengkapi kode sebelum Generate.`,'error');}
}
function syncPoleQuotaFromInventory(result){
 if(!result||!Array.isArray(result.items))return;
 const counts={};for(const item of result.items){const code=String(item.group_code||'').trim().toUpperCase();if(code)counts[code]=(counts[code]||0)+1;}
 for(const row of document.querySelectorAll('#poleGroupRows [data-pole-row]')){const number=row.querySelector('[data-pole-number]')?.value||'';const category=row.querySelector('[data-pole-category]')?.value||'NEW';const code=`${category==='EXT'?'POLE_EXT':'POLE'}_${number}`;if(Object.prototype.hasOwnProperty.call(counts,code)){const input=row.querySelector('[data-pole-count]');if(input)input.value=counts[code];}}
}

function renderInventory(workflow,result){
 const box=$(`inventory-${workflow}`);const rows=result.items||[];const needs=result.needs_review||0;
 // Duplicate findings are returned by the inventory API. Keep this defensive
 // for older sessions/responses that do not include the findings property.
 const hasGroup=['fat_line','pole','opm_fat'].includes(workflow);
 const workflowLabel={pole:'Pole',fdt:'FDT',fat_line:'FAT Line',before_splitter:'Before Splitter',after_splitter:'After Splitter',opm_fat:'OPM FAT',punchlist:'Punchlist'}[workflow]||workflow;
 const stateLabels={pole:['Sudah dikelompokkan','Belum dikelompokkan'],fdt:['Terdaftar','Perlu diperiksa'],fat_line:['Penetapan lengkap','Perlu ditinjau'],before_splitter:['Terdaftar','Perlu diperiksa'],after_splitter:['Caption tersedia','Perlu dilengkapi'],opm_fat:['Line ditentukan','Perlu ditinjau'],punchlist:['Status lengkap','Status perlu dilengkapi']};
 const [readyLabel,reviewLabel]=stateLabels[workflow]||['Lengkap','Perlu diperiksa'];
 const statusOptions=workflow==='punchlist'?['BEFORE','AFTER']:['TERBUKA','TERTUTUP'];
 box.hidden=false;
 if(workflow==='fdt'){const count=$('fdt-auto-count');if(count)count.textContent=`${result.total_photos||0} foto terdeteksi dari hasil pemeriksaan.`;}
 box.innerHTML=`<details class="inventory-collapse"><summary><div class="inventory-head"><div><b>Foto ${esc(workflowLabel)}</b><small>${result.total_photos} foto · ${result.ready} ${esc(readyLabel.toLowerCase())} · ${needs} ${esc(reviewLabel.toLowerCase())}</small></div><span class="inventory-badge ${needs?'warn':'ok'}">${needs?reviewLabel:readyLabel}</span><span class="collapse-hint">Buka inventaris</span></div></summary><div class="inventory-collapse-body">
 ${(()=>{const duplicates=(Array.isArray(result.findings)?result.findings:[]).filter(finding=>finding?.code==='DUPLICATE_PHOTO');return duplicates.length?`<div class="inventory-warning" role="status"><b>${duplicates.length} foto duplikat terdeteksi.</b> Semua foto tetap dipertahankan dalam inventaris dan tidak dihapus otomatis. Hapus sumber hanya jika Anda memang menghendakinya.</div>`:'';})()}
 <div class="gallery-toolbar"><label><input type="checkbox" data-gallery-select-all> Pilih semua</label><span>${rows.length} foto ditemukan</span><input type="search" data-gallery-search placeholder="Cari nama file atau kode…"></div>
 <div class="inventory-gallery">${rows.map(item=>`<article class="inventory-photo-card" data-inv-row="${esc(item.relative_path)}">
 <label class="photo-select"><input type="checkbox" data-gallery-select aria-label="Pilih ${esc(item.filename)}"></label>
 ${(item.thumbnail_url||item.thumbnail_data_url)?`<button type="button" class="inventory-thumb-button" data-preview-src="${esc(`/api/inventory/session/${result.session_id}/photo?path=${encodeURIComponent(item.relative_path||'')}`)}" data-preview-name="${esc(item.filename)}" aria-label="Lihat foto ${esc(item.filename)} resolusi asli"><img class="inventory-thumb" loading="lazy" src="${esc(item.thumbnail_url||item.thumbnail_data_url)}" alt="Pratinjau ${esc(item.filename)}"><span class="thumb-zoom-hint">Lihat resolusi asli ↗</span></button>`:`<div class="inventory-thumb no-thumb">Pratinjau tidak tersedia</div>`}
 <div class="photo-card-body"><b class="photo-filename" title="${esc(item.relative_path)}">${esc(item.filename)}</b><small>${(item.size_bytes/1024).toFixed(1)} KB · ${esc(item.format)}</small>
 ${(()=>{const h=item.zip_hierarchy;if(!h)return '';if(workflow==='after_splitter')return `<small>Hierarki ZIP · Splitter ${esc(h.group_code||'belum terdeteksi')}${h.ambiguous?' · perlu pemeriksaan':''}</small>`;if(workflow==='opm_fat')return `<small>Hierarki ZIP · Grup ${esc(h.parent_group_code||'belum jelas')} → Subgrup ${esc(h.subgroup_code||'belum terdeteksi')}${h.parent_inferred?' · induk disimpulkan dari kode subgrup':''}${h.ambiguous?' · konflik, perlu pemeriksaan':''}</small>`;return '';})()}
 ${workflow==='fat_line'?fatInventoryCodeControl(item):hasGroup?`<label class="photo-field"><span>Kode / Line</span><input class="inv-input" data-inv-field="group_code" data-original="${esc(item.group_code||'')}" value="${esc(item.group_code||'')}" placeholder="Masukkan kode"></label>`:''}
 ${['fat_line','punchlist'].includes(workflow)?`<label class="photo-field"><span>Status</span><select class="inv-input" data-inv-field="status" data-original="${esc(item.status||'')}"><option value="">Belum ditentukan</option>${statusOptions.map(x=>`<option value="${x}" ${item.status===x?'selected':''}>${x}</option>`).join('')}</select></label>`:''}
 <label class="photo-field"><span>Urutan</span><input class="inv-input order-input" type="number" min="1" step="1" data-inv-field="order" data-original="${item.order??''}" value="${item.order??''}" placeholder="Otomatis"></label>
 <div class="photo-state"><span class="state-pill ${item.state==='READY'?'ready':'review'}">${item.state==='READY'?readyLabel:reviewLabel}</span>${item.reason?`<small>${esc(item.reason)}</small>`:''}${item.duplicate_of?`<small>Salinan dari: ${esc(item.duplicate_of)}</small>`:''}</div>
 <div class="photo-item-actions">${workflow==='pole'?`<label class="photo-field"><span>Duplikasi ke POLE</span><select data-duplicate-target><option value="">Pilih POLE tujuan</option>${[...new Set(rows.map(x=>String(x.group_code||'').trim()).filter(Boolean))].sort().map(code=>`<option value="${esc(code)}">${esc(code)}</option>`).join('')}</select></label><label class="photo-field"><span>Jumlah salinan</span><input type="number" min="1" max="20" value="1" data-duplicate-count></label><button type="button" class="button button-quiet" data-photo-duplicate>Duplikasi foto</button>`:''}<button type="button" class="button button-quiet photo-delete-button" data-photo-delete>Hapus foto ini</button></div></div></article>`).join('')}</div>
 <div class="gallery-bulk"><span>Aksi untuk foto terpilih</span>${workflow==='fat_line'?`<select data-bulk-fat-code><option value="">Kode FAT</option>${['A','B','C','D','E'].map(x=>`<option>${x}</option>`).join('')}<option value="CUSTOM">Custom</option></select><input data-bulk-fat-custom placeholder="Kode huruf custom" hidden>`:hasGroup?`<input data-bulk-group placeholder="Kode / Line tujuan">`:''}${['fat_line','punchlist'].includes(workflow)?`<select data-bulk-status><option value="">Pilih status</option>${statusOptions.map(x=>`<option>${x}</option>`).join('')}</select>`:''}<button type="button" class="button button-quiet" data-apply-bulk>Gunakan pada pilihan</button></div>
 <div class="inventory-foot"><span>${workflow==='pole'?'Pastikan setiap foto telah ditetapkan ke kelompok Pole yang benar.':'Periksa kode, status, dan urutan foto. Perubahan baru berlaku setelah disimpan.'} Sesi foto disimpan sementara agar koreksi berikutnya tidak perlu mengunggah ulang sumber.</span><button type="button" class="button button-primary" data-apply-inventory="${workflow}">Simpan perubahan</button></div></div>`;
 const inventoryDisclosure=box.querySelector('.inventory-collapse'),disclosureHint=box.querySelector('.collapse-hint');inventoryDisclosure?.addEventListener('toggle',()=>{if(disclosureHint)disclosureHint.textContent=inventoryDisclosure.open?'Tutup inventaris':'Buka inventaris';});
 if(workflow==='fat_line')syncFatQuotaFromInventory(result);if(workflow==='pole')syncPoleQuotaFromInventory(result);
 const selectAll=box.querySelector('[data-gallery-select-all]');
 selectAll?.addEventListener('change',()=>box.querySelectorAll('[data-gallery-select]').forEach(x=>x.checked=selectAll.checked));
 box.querySelectorAll('[data-photo-delete]').forEach(button=>button.addEventListener('click',async()=>{const card=button.closest('[data-inv-row]'),path=card?.dataset.invRow;if(!path||!inventoryResults[workflow]?.session_id)return;if(!(await atpConfirm(`Hapus foto ${path} dari inventaris? File sumber asli tidak diubah.`)))return;button.disabled=true;try{const response=await fetch(`/api/inventory/session/${inventoryResults[workflow].session_id}/photos/delete`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paths:[path]})});const data=await response.json();if(!response.ok)throw new Error(data.detail||'Penghapusan foto gagal.');inventoryResults[workflow]=data;inventoryCorrections[workflow]=data.corrections||{};renderInventory(workflow,data);updatePreflight();status(`Foto dihapus dari inventaris. ${data.total_photos} foto tersisa.`, 'success');}catch(error){status(error.message,'error');button.disabled=false;}}));
 box.querySelectorAll('[data-photo-duplicate]').forEach(button=>button.addEventListener('click',async()=>{const card=button.closest('[data-inv-row]'),path=card?.dataset.invRow,target=card?.querySelector('[data-duplicate-target]')?.value,count=Number(card?.querySelector('[data-duplicate-count]')?.value||1);if(!path||!target){status('Pilih POLE tujuan duplikasi terlebih dahulu.','error');return;}button.disabled=true;try{const response=await fetch(`/api/inventory/session/${inventoryResults[workflow].session_id}/photos/duplicate`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path,target_group:target,count})});const data=await response.json();if(!response.ok)throw new Error(data.detail||'Duplikasi foto gagal.');inventoryResults[workflow]=data;inventoryCorrections[workflow]=data.corrections||{};renderInventory(workflow,data);updatePreflight();status(`${count} salinan foto dibuat dan dimasukkan ke POLE ${target}.`, 'success');}catch(error){status(error.message,'error');button.disabled=false;}}));
 box.querySelector('[data-gallery-search]')?.addEventListener('input',e=>{const q=e.target.value.toLowerCase();box.querySelectorAll('[data-inv-row]').forEach(card=>card.hidden=!card.textContent.toLowerCase().includes(q));});
 box.querySelector('[data-apply-bulk]')?.addEventListener('click',()=>{
  const selected=[...box.querySelectorAll('[data-gallery-select]:checked')].map(x=>x.closest('[data-inv-row]'));
  if(!selected.length){status('Pilih minimal satu foto untuk aksi massal.','error');return;}
  const group=box.querySelector('[data-bulk-group]')?.value.trim();const fatChoice=box.querySelector('[data-bulk-fat-code]')?.value;const fatCustom=box.querySelector('[data-bulk-fat-custom]')?.value.trim().toUpperCase();const fatGroup=fatChoice==='CUSTOM'?fatCustom:fatChoice;const state=box.querySelector('[data-bulk-status]')?.value;
  if((box.querySelector('[data-bulk-group]')&&!group||box.querySelector('[data-bulk-fat-code]')&&fatChoice==='CUSTOM'&&!fatCustom)&&!state){status('Pilih kode grup atau status yang akan diterapkan.','error');return;}
  selected.forEach(card=>{const g=card.querySelector('[data-inv-field="group_code"]');if(g&&group)g.value=group;const fg=card.querySelector('[data-fat-inv-code]');if(fg&&fatGroup){fg.value=['A','B','C','D','E'].includes(fatGroup)?fatGroup:'CUSTOM';const custom=card.querySelector('[data-fat-inv-custom]');if(custom){custom.hidden=fg.value!=='CUSTOM';custom.value=fg.value==='CUSTOM'?fatGroup:'';}}const st=card.querySelector('[data-inv-field="status"]');if(st&&state)st.value=state;});
  status(`${selected.length} foto diperbarui di formulir. Tekan “Simpan perubahan” untuk menerapkan.`,'success');
 });
}
async function uploadFileResumable(workflow,file,index,onProgress){
 let browserId=localStorage.getItem('wg_upload_client_id');if(!browserId){browserId=crypto.randomUUID();localStorage.setItem('wg_upload_client_id',browserId);}
 const clientKey=[browserId,workflow,index,file.name,file.size,file.lastModified].join('|');
 const init=await fetch('/api/upload/init',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({filename:file.name,size:file.size,client_key:clientKey})});
 const info=await init.json();if(!init.ok)throw new Error(info.detail||'Tidak dapat memulai upload');
 if(info.completed)return info.upload_id;
 const chunkSize=info.chunk_size,count=Math.ceil(file.size/chunkSize),received=new Set(info.received_chunks||[]);let completedChunks=received.size;onProgress?.(file.name,completedChunks,count);
 for(let i=0;i<count;i++){
  if(received.has(i))continue;
  const chunk=file.slice(i*chunkSize,Math.min(file.size,(i+1)*chunkSize));let ok=false,lastError;
  for(let attempt=1;attempt<=3&&!ok;attempt++){
   try{const r=await fetch(`/api/upload/${info.upload_id}/chunk/${i}`,{method:'PUT',headers:{'Content-Type':'application/octet-stream'},body:chunk});const j=await r.json();if(!r.ok)throw new Error(j.detail||`Chunk ${i+1} gagal`);ok=true;}
   catch(err){lastError=err;if(attempt<3)await new Promise(resolve=>setTimeout(resolve,500*attempt));}
  }
  if(!ok)throw new Error(`Upload ${file.name} terhenti pada bagian ${i+1}/${count}: ${lastError?.message||'koneksi gagal'}`);
  completedChunks++;onProgress?.(file.name,completedChunks,count);
 }
 const complete=await fetch(`/api/upload/${info.upload_id}/complete`,{method:'POST'});const done=await complete.json();if(!complete.ok)throw new Error(done.detail?.message||done.detail||'Finalisasi upload gagal');
 return info.upload_id;
}
function persistInventorySession(workflow,sessionId){const saved=JSON.parse(localStorage.getItem('wg_inventory_sessions')||'{}');saved[workflow]=sessionId;localStorage.setItem('wg_inventory_sessions',JSON.stringify(saved));}
function saveProjectDraft(){
 try{
  const specs={};for(const w of WORKFLOWS){if($(`enabled-${w.id}`)?.checked){try{specs[w.id]=readSpec(w);}catch{}}}
  const configValues={};document.querySelectorAll('[data-config]').forEach(el=>configValues[el.dataset.config]=el.value);
  const draft={project_name:$('project_name')?.value||'',identity:readIdentity(),configValues,enabled:Object.fromEntries(WORKFLOWS.map(w=>[w.id,$(`enabled-${w.id}`)?.checked||false])),specs};
  localStorage.setItem('wg_project_draft',JSON.stringify(draft));
 }catch{}
}
function restoreProjectDraft(){
 let draft;try{draft=JSON.parse(localStorage.getItem('wg_project_draft')||'null');}catch{return;}if(!draft)return;
 $('project_name').value=draft.project_name||'';
 for(const key of ['region','olt_name','cluster_name','cluster_id'])if(draft.identity?.[key]!==undefined)$(key).value=draft.identity[key];
 for(const [key,value] of Object.entries(draft.configValues||{})){const el=document.querySelector(`[data-config="${CSS.escape(key)}"]`);if(el)el.value=value;}
 for(const w of WORKFLOWS){
  const on=!!draft.enabled?.[w.id];$(`enabled-${w.id}`).checked=on;$(`card-${w.id}`).classList.toggle('is-enabled',on);let expanded=on;try{expanded=JSON.parse(localStorage.getItem('wg_workflow_expanded')||'{}')[w.id]??on;}catch{}setWorkflowExpanded(w.id,!!expanded);
  const spec=draft.specs?.[w.id];if(!spec)continue;
  if(w.id==='pole'){const holder=$('poleGroupRows');if(holder?.nextElementSibling?.matches('[data-add-pole]'))holder.nextElementSibling.remove();if(holder)holder.outerHTML=poleRows(spec.groups||[]);if($('pole-caption'))$('pole-caption').value=spec.caption_mode||'YES';}
  if(w.id==='fdt'){const count=$('fdt-auto-count');if(count)count.textContent='Jumlah akan dihitung setelah foto diperiksa.';}
  if(w.id==='fat_line'){const el=document.querySelector('[data-rows="fat_codes"]');if(el)el.innerHTML=(spec.codes||[]).map(code=>fatCodeRow(code,spec.photo_counts_by_code?.[code]||0)).join('');}
  if(w.id==='before_splitter')$('before-prefix').value=spec.prefix||'';
  if(w.id==='after_splitter'){$('after-prefix').value=spec.prefix||'';$('after-captions').value=(spec.captions||[]).join('\n');$('after-update').checked=spec.update_captions!==false;}
  if(w.id==='opm_fat'){const el=document.querySelector('[data-rows="opm_lines"]');if(el)el.innerHTML=(spec.line_groups||[]).map(x=>`<div class="data-row"><input data-row-value="opm_lines" value="${esc(x.code)}"><input data-row-count="opm_lines" type="number" min="0" step="1" value="${Number(x.photo_count||0)}"><button type="button" class="remove-row" aria-label="Hapus baris">×</button></div>`).join('');if($('opm-captions'))$('opm-captions').value=(spec.captions||[]).join('\n');if($('opm-update'))$('opm-update').checked=spec.update_captions!==false;}
  if(w.id==='punchlist'){const el=document.querySelector('[data-rows="work_types"]');if(el)el.innerHTML=(spec.work_types||[]).map(x=>`<div class="data-row single"><input data-row-value="work_types" value="${esc(x)}"><button type="button" class="remove-row" aria-label="Hapus baris">×</button></div>`).join('');}
 }
}
async function restoreInventorySessions(){
 let saved={};try{saved=JSON.parse(localStorage.getItem('wg_inventory_sessions')||'{}');}catch{}
 for(const [workflow,sessionId] of Object.entries(saved)){
  if(!WORKFLOWS.some(w=>w.id===workflow)||!sessionId)continue;
  try{const r=await fetch(`/api/inventory/session/${sessionId}`);if(!r.ok){delete saved[workflow];continue;}const data=await r.json();inventoryResults[workflow]=data;inventoryCorrections[workflow]=data.corrections||{};const toggle=$(`enabled-${workflow}`);if(toggle){toggle.checked=true;$(`card-${workflow}`).classList.add('is-enabled');let expanded=true;try{expanded=JSON.parse(localStorage.getItem('wg_workflow_expanded')||'{}')[workflow]??true;}catch{}setWorkflowExpanded(workflow,!!expanded);}renderInventory(workflow,data);}
  catch{delete saved[workflow];}
 }
 localStorage.setItem('wg_inventory_sessions',JSON.stringify(saved));updatePreflight();
}
function setInventoryProgress(workflow,label,percent,detail=''){
 const host=$(`inventory-live-progress-${workflow}`);if(!host)return;host.hidden=false;
 host.querySelector('[data-inventory-progress-label]').textContent=label;
 host.querySelector('[data-inventory-progress-percent]').textContent=Number.isFinite(percent)?`${percent}%`:'—';
 const bar=host.querySelector('[data-inventory-progress-bar]');bar.style.width=Number.isFinite(percent)?`${Math.max(0,Math.min(100,percent))}%`:'0%';bar.classList.toggle('indeterminate',!Number.isFinite(percent));
 host.querySelector('[data-inventory-progress-detail]').textContent=detail;
}
async function runInventory(workflow,corrections={}){
 const input=$(`files-${workflow}`);const uploads=selectedFiles[workflow]||[...input.files].map(file=>({file,precompressed:false}));
 if(!inventoryResults[workflow]?.session_id&&!uploads.length){status(`Pilih foto atau ZIP untuk ${WORKFLOWS.find(w=>w.id===workflow)?.name||'dokumentasi'} terlebih dahulu.`,'error');return;}
 const button=document.querySelector(`[data-inventory="${workflow}"]`);if(button){button.disabled=true;button.textContent='Memeriksa…';}setInventoryProgress(workflow,'Menyiapkan sumber foto',0,'Memeriksa berkas yang dipilih dan menyiapkan upload resumable.');
 try{
  let response,data;
  if(inventoryResults[workflow]?.session_id){
   setInventoryProgress(workflow,'Menyimpan koreksi dan memeriksa ulang inventaris',null,'Aplikasi sedang menerapkan perubahan kode, status, dan urutan foto.');response=await fetch(`/api/inventory/session/${inventoryResults[workflow].session_id}/corrections`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({corrections})});
  }else{
   const uploadIds=[];let doneBytes=0;const totalBytes=uploads.reduce((n,item)=>n+item.file.size,0);
   for(let i=0;i<uploads.length;i++){
    const file=uploads[i].file;
    uploadIds.push(await uploadFileResumable(workflow,file,i+1,(name,chunk,total)=>{const filePct=chunk/Math.max(1,total);const percent=Math.round((doneBytes+file.size*filePct)/Math.max(1,totalBytes)*100);setInventoryProgress(workflow,'Mengunggah sumber foto',percent,`${name} · bagian ${chunk}/${total} · ${((doneBytes+file.size*filePct)/1048576).toFixed(1)} MB`);status(`Pemeriksaan ${WORKFLOWS.find(w=>w.id===workflow)?.name||workflow} · mengunggah ${name}: bagian ${chunk}/${total} (${percent}%).`);}));
    doneBytes+=file.size;setInventoryProgress(workflow,'Upload sumber selesai',Math.round(doneBytes/Math.max(1,totalBytes)*100),`${i+1}/${uploads.length} berkas · ${(doneBytes/1048576).toFixed(1)} MB dari ${(totalBytes/1048576).toFixed(1)} MB.`);
   }
   const precompressedFiles=uploads.flatMap((item,index)=>{const prefix=`${String(index+1).padStart(5,'0')}_${item.file.name}`;return [...(item.precompressed?[`${workflow}::${prefix}`]:[]),...(item.precompressedPaths||[]).map(path=>`${workflow}::${prefix}/${path}`)];});
   const progressId=(crypto.randomUUID?crypto.randomUUID().replaceAll('-',''):[...crypto.getRandomValues(new Uint8Array(16))].map(x=>x.toString(16).padStart(2,'0')).join(''));
   setInventoryProgress(workflow,'Mengekstrak ZIP dan memeriksa foto',null,'Aplikasi sedang membaca struktur arsip. Progres pemindaian akan diperbarui berdasarkan jumlah file yang benar-benar diperiksa.');
   const inventoryRequest=fetch('/api/inventory/preview-upload',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({workflow,upload_ids:uploadIds,corrections,precompressed_files:precompressedFiles,progress_id:progressId})});
   const inventoryPoll=setInterval(async()=>{try{const progressResponse=await fetch(`/api/inventory/progress/${progressId}`,{cache:'no-store'});if(progressResponse.ok){const progress=await progressResponse.json();setInventoryProgress(workflow,progress.stage_label||'Memeriksa inventaris',progress.percent,progress.message||'');if(progress.status==='completed'||progress.status==='failed')clearInterval(inventoryPoll);}}catch{}},400);
   response=await inventoryRequest;clearInterval(inventoryPoll);
  }
  data=await response.json();if(!response.ok){const detail=data.detail;throw new Error(typeof detail==='string'?detail:(detail?.message||JSON.stringify(detail||data)||'Pemeriksaan foto gagal'));}
  inventoryResults[workflow]=data;inventoryCorrections[workflow]=data.corrections||corrections;setInventoryProgress(workflow,'Pemeriksaan selesai',100,`${data.total_photos} foto · ${data.ready} siap · ${data.needs_review} perlu ditinjau.`);if(data.session_id)persistInventorySession(workflow,data.session_id);renderInventory(workflow,data);updatePreflight();status(`Foto ${WORKFLOWS.find(w=>w.id===workflow)?.name||'dokumentasi'}: ${data.total_photos} ditemukan, ${data.needs_review} perlu ditinjau.`,data.needs_review?'':'success');return data;
 }catch(error){setInventoryProgress(workflow,'Pemeriksaan gagal',null,error.message||String(error));status(error.message||String(error),'error');throw error;}
 finally{if(button){button.disabled=false;button.textContent='Periksa foto';}}
}
function normalizePoleUiCode(value){
 const raw=String(value||'').trim().toUpperCase().replace(/[_-]+/g,' ').replace(/\s+/g,' ');
 const match=raw.match(/^(?:(NEW|EXT)\s+)?POLE(?:\s+(?:NEW|EXT))?\s+(\d{1,4})$/);
 if(!match)throw new Error(`Kode grup Pole tidak valid: ${value}. Gunakan nomor tiang dan kategori NEW/EXT.`);
 return `${(match[1]==='EXT'||/\bEXT\b/.test(raw))?'EXT POLE':'POLE'} ${match[2]}`;
}
async function applyInventoryCorrections(workflow){
 const corrections=inventoryCorrectionValues(workflow);
 if(workflow==='pole'){
  const groups=readSpec(WORKFLOWS.find(w=>w.id==='pole')).groups;
  if(!groups.length)throw new Error('Pole: tambahkan minimal satu kelompok terlebih dahulu.');
  const quotas=new Map();
  for(const group of groups){
   const code=normalizePoleUiCode(group.group_code);
   if(quotas.has(code))throw new Error(`Kelompok Pole ${code} terduplikasi.`);
   if(!group.physical_size)throw new Error(`Ukuran fisik ${code} wajib diisi.`);
   if(!Number.isInteger(group.photo_count)||group.photo_count<0)throw new Error(`Jumlah foto ${code} tidak valid.`);
   quotas.set(code,group.photo_count);
  }
  const inventory=inventoryResults.pole;
  if(!inventory)throw new Error('Periksa foto Pole terlebih dahulu.');
  const total=[...quotas.values()].reduce((a,b)=>a+b,0);
  if(total!==inventory.total_photos)throw new Error(`Total kuota Pole ${total} tidak sama dengan ${inventory.total_photos} foto pada daftar foto.`);
  const rows=[...$(`inventory-${workflow}`).querySelectorAll('[data-inv-row]')];
  const unassigned=[];
  for(const row of rows){
   const path=row.dataset.invRow,input=row.querySelector('[data-inv-field="group_code"]');
   const code=String(input?.value||'').trim();
   if(!code){unassigned.push(row);continue;}
   const normalized=normalizePoleUiCode(code);
   if(!quotas.has(normalized))throw new Error(`Foto ${path}: grup ${normalized} belum dibuat pada konfigurasi Pole.`);
   const remaining=quotas.get(normalized)-1;
   if(remaining<0)throw new Error(`Jumlah foto yang terdeteksi untuk ${normalized} melebihi kuota yang Anda masukkan.`);
   quotas.set(normalized,remaining);
   corrections[path]={...(corrections[path]||{}),group_code:normalized};
  }
  // Unlabelled photos are assigned in inventory's stable natural FIFO order,
  // consuming the remaining user-confirmed quotas. This avoids forcing the
  // user to type a Pole group code on every photo when the archive has none.
  for(const row of unassigned){
   const path=row.dataset.invRow;
   const next=[...quotas.entries()].find(([,remaining])=>remaining>0);
   if(!next)throw new Error('Kuota kelompok Pole habis sebelum semua foto dialokasikan.');
   const [code,remaining]=next;quotas.set(code,remaining-1);
   const input=row.querySelector('[data-inv-field="group_code"]');if(input)input.value=code;
   corrections[path]={...(corrections[path]||{}),group_code:code};
  }
  const leftover=[...quotas.entries()].filter(([,remaining])=>remaining>0);
  if(leftover.length)throw new Error('Kuota belum terpenuhi: '+leftover.map(([code,n])=>`${code}: ${n} foto`).join(', '));
 }
 if(workflow==='fat_line'){
  const spec=readSpec(WORKFLOWS.find(w=>w.id==='fat_line')), inventory=inventoryResults.fat_line;
  if(!inventory)throw new Error('Periksa foto FAT Line terlebih dahulu.');
  if(!spec.codes.length)throw new Error('Tambahkan kode FAT Line dan jumlah fotonya terlebih dahulu.');
  if(spec.codes.some(code=>!/^[A-Z]+$/i.test(String(code).trim())))throw new Error('Kode FAT Line hanya boleh berupa huruf.');
  const rows=[...$(`inventory-${workflow}`).querySelectorAll('[data-inv-row]')], unassigned=[];
  const remaining=new Map(spec.codes.map(code=>[String(code).trim().toUpperCase(),Math.max(0,Number(spec.photo_counts_by_code[code]||0))]));
  // Preserve each explicit code. A quota mismatch must not prevent unrelated
  // status/code edits from being saved; quota validation remains a generate-time check.
  for(const row of rows){
   const path=row.dataset.invRow,select=row.querySelector('[data-fat-inv-code]');
   let code=select?.value==='CUSTOM'?row.querySelector('[data-fat-inv-custom]')?.value.trim().toUpperCase():select?.value;
   code=String(code||'').trim().toUpperCase();
   if(!code){unassigned.push(row);continue;}
   if(!/^[A-Z]+$/.test(code))throw new Error(`Foto ${path}: kode FAT harus huruf saja.`);
   corrections[path]={...(corrections[path]||{}),group_code:code};
   if(remaining.has(code))remaining.set(code,Math.max(0,remaining.get(code)-1));
  }
  // FIFO-fill only genuinely unassigned photos and only while a configured
  // quota remains. Never block saving status corrections because a quota is incomplete.
  for(const row of unassigned){
   const next=[...remaining.entries()].find(([,count])=>count>0);
   if(!next)continue;
   const [code,count]=next;remaining.set(code,count-1);
   const select=row.querySelector('[data-fat-inv-code]');
   if(select)select.value=['A','B','C','D','E'].includes(code)?code:'CUSTOM';
   const custom=row.querySelector('[data-fat-inv-custom]');
   if(custom){custom.hidden=['A','B','C','D','E'].includes(code);custom.value=custom.hidden?'':code;}
   corrections[row.dataset.invRow]={...(corrections[row.dataset.invRow]||{}),group_code:code};
  }
  // Snapshot every FAT Line field. This makes the save operation deterministic
  // even when a control was changed before the gallery finished rendering or
  // when the browser's dirty-state comparison missed an event.
  for(const row of rows){
   const path=row.dataset.invRow,select=row.querySelector('[data-fat-inv-code]');
   const selected=select?.value==='CUSTOM'?row.querySelector('[data-fat-inv-custom]')?.value.trim().toUpperCase():select?.value;
   const code=String(selected||'').trim().toUpperCase();
   const state=String(row.querySelector('[data-inv-field="status"]')?.value||'').trim().toUpperCase();
   corrections[path]={...(corrections[path]||{}),group_code:code||null,status:state||null};
  }
 }
 await runInventory(workflow,corrections);
}
function renderConfig(){
 $('configGroups').innerHTML=Object.entries(schema.groups).map(([group,items])=>`<div class="config-group"><h4>${group.replaceAll('_',' ')}</h4><div class="config-fields">${Object.entries(items).map(([key,sp])=>{const val=defaults.values[key],type=sp.type==='string'?'text':'number',step=sp.type==='number'?'any':'1';return `<label class="config-field"><span>${key.replaceAll('_',' ')}</span><input data-config="${key}" type="${type}" value="${esc(val)}" ${sp.min!==undefined?`min="${sp.min}"`:''} ${sp.max!==undefined?`max="${sp.max}"`:''} step="${step}"><small>${sp.unit||''}</small></label>`;}).join('')}</div></div>`).join('');
}
$('configGroups').addEventListener('input',updatePreflight);
function status(msg,kind=''){ $('formStatus').textContent=msg;$('formStatus').className=kind;}
function updateCapacityLabels(){}
function updatePreflight(){
 const active=WORKFLOWS.filter(w=>$(`enabled-${w.id}`).checked);const missing=active.filter(w=>!$(`files-${w.id}`).files.length&&!inventoryResults[w.id]?.session_id);const unreviewed=active.filter(w=>!inventoryResults[w.id]);const needs=active.filter(w=>inventoryResults[w.id]?.needs_review>0);const dirty=active.filter(w=>inventoryResults[w.id]&&hasUnsavedInventoryChanges(w.id));const el=$('preflight');
 const ready=active.length&&!missing.length&&!unreviewed.length&&!needs.length&&!dirty.length;
 el.className='preflight '+(ready?'ready':(missing.length||needs.length||dirty.length)?'invalid':'');
 $('preflightText').textContent=!active.length?'Belum ada jenis dokumentasi yang diaktifkan.':missing.length?`Foto belum dipilih: ${missing.map(w=>w.name).join(', ')}.`:unreviewed.length?`Foto belum diperiksa: ${unreviewed.map(w=>w.name).join(', ')}.`:needs.length?`Masih ada foto yang perlu dilengkapi: ${needs.map(w=>w.name).join(', ')}.`:dirty.length?`Ada penetapan foto yang belum disimpan: ${dirty.map(w=>w.name).join(', ')}.`:`${active.length} jenis dokumentasi aktif · seluruh foto sudah diperiksa.`;
 updateProcessSummary(active);updateCapacityLabels();
}
function updateProcessSummary(active){
 const total=active.reduce((n,w)=>n+(inventoryResults[w.id]?.total_photos||0),0);const capacity=Number(document.querySelector('[data-config="max_slots_per_sheet"]')?.value||8);
 const estimateFor=w=>{
  const count=inventoryResults[w.id]?.total_photos||0;if(w.id==='pole'){return [...document.querySelectorAll('[data-pole-row]')].reduce((n,row)=>{const qty=Number(row.querySelector('[data-pole-count]')?.value||0);return n+Math.ceil(qty/Math.max(1,capacity));},0);}return Math.ceil(count/Math.max(1,capacity));
 };
 const estimate=active.reduce((n,w)=>n+estimateFor(w),0);
 $('summaryHeadline').textContent=`${active.length} jenis dokumentasi · ${total} foto · estimasi ${estimate} sheet`;
 $('summaryDetails').innerHTML=`<div class="summary-grid"><div><b>Region</b><span>${esc($('region').value||'—')}</span></div><div><b>OLT Name</b><span>${esc($('olt_name').value||'—')}</span></div><div><b>Cluster</b><span>${esc($('cluster_name').value||'—')}</span></div><div><b>Cluster ID</b><span>${esc($('cluster_id').value||'—')}</span></div></div><ul>${active.map(w=>`<li>${esc(w.name)}: ${inventoryResults[w.id]?.total_photos??'belum diperiksa'} foto · ${inventoryResults[w.id]?estimateFor(w)+' estimasi sheet':'—'}</li>`).join('')}</ul><p>Nama file output: ${esc($('project_name').value||'belum diisi')}. Dokumen ATP: ${esc($('dokumenAtp').files[0]?.name||'tidak digunakan')}.</p>`;
}
function renderConfigDefaults(){if(!defaults)return;renderConfig();}
async function init(){
 renderWorkflows();
 try{const catalog=await fetch('/api/template/catalog');if(catalog.ok){const data=await catalog.json();defaultPoleTemplateOptions=data.pole_templates;}}catch(e){}
 try{const auth=await nativeFetch('/api/auth/status').then(r=>r.json());if(auth.required){if($('authPanel'))$('authPanel').hidden=false;if(!sessionStorage.getItem('wg_access_token')){if($('healthText'))$('healthText').textContent='Akses diperlukan';return;}}}catch(e){if($('healthText'))$('healthText').textContent='Layanan lokal tidak tersedia';return;}
 try{const [s,d]=await Promise.all([fetch('/api/config/schema'),fetch('/api/config/default')]);if(!s.ok||!d.ok)throw new Error('Konfigurasi aplikasi gagal dimuat');schema=await s.json();defaults=await d.json();renderConfig();restoreProjectDraft();}
 catch(e){status(e.message,'error');}
 try{const h=await fetch('/api/health');const j=await h.json();if($('healthText'))$('healthText').textContent='Aplikasi siap';}catch(e){if($('healthText'))$('healthText').textContent='Layanan lokal tidak tersedia';}
 updatePreflight();
 await restoreInventorySessions();
}
$('guideOpen').addEventListener('click',()=>{const dialog=$('guidePanel');if(!dialog.open)dialog.showModal();});
$('guideClose').addEventListener('click',()=>$('guidePanel').close());
$('guidePanel').addEventListener('click',e=>{if(e.target===$('guidePanel'))$('guidePanel').close();});
$('workflowList').addEventListener('click',e=>{const trigger=e.target.closest('[data-preview-src]');if(!trigger)return;const image=$('photoLightboxImage');image.src=trigger.dataset.previewSrc;image.alt=trigger.dataset.previewName||'Foto original';$('photoLightboxCaption').textContent=(trigger.dataset.previewName||'Foto')+' · resolusi sumber';$('photoLightbox').showModal();});
$('photoLightboxClose').addEventListener('click',()=>$('photoLightbox').close());
$('photoLightbox').addEventListener('click',e=>{if(e.target===$('photoLightbox'))$('photoLightbox').close();});
$('saveAccessToken')?.addEventListener('click',()=>{const token=$('accessToken').value.trim();if(!token){status('Masukkan token akses.','error');return;}sessionStorage.setItem('wg_access_token',token);location.reload();});
$('resetConfig').addEventListener('click',()=>{renderConfigDefaults();status('Default konfigurasi dipulihkan.','success');});
$('saveProfile').addEventListener('click',async()=>{try{const configuration=readConfiguration();const id=($('project_name').value||'default').toLowerCase().replace(/[^a-z0-9_-]/g,'-').replace(/^-+|-+$/g,'')||'default';const r=await fetch('/api/config/profile',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile_type:'project',profile_id:id,configuration})});const j=await r.json();if(!r.ok)throw new Error(j.detail||'Gagal menyimpan profil');status('Profil konfigurasi berhasil disimpan.','success');}catch(e){status(e.message,'error');}});
$('workflowList').addEventListener('change',async e=>{
 const input=e.target.closest('[data-caption-import]');if(!input||!input.files[0]){updatePreflight();return;}
 const fd=new FormData();fd.append('file',input.files[0],input.files[0].name);
 try{const r=await fetch('/api/captions/parse',{method:'POST',body:fd});const j=await r.json();if(!r.ok)throw new Error(j.detail||'Impor caption gagal');const target=$(input.dataset.captionImport==='after_splitter'?'after-captions':'opm-captions');target.value=j.captions.join('\n');status(`${j.count} posisi caption diimpor; ${j.empty_positions.length} posisi kosong dipertahankan.`,'success');}
 catch(err){status(err.message,'error');}finally{input.value='';}
});
let dokumenAtpInspection=null;

function buildAtpCaptionGroups(source, includeAfter=true, includeOpm=true){
 const feeder=source?.feeder||{},distribution=source?.distribution||{},blocks=distribution.blocks||{},groups=[];
 const feederValues=Array.isArray(feeder.captions)?feeder.captions:[];
 if(includeAfter)for(let offset=0,number=1;offset<feederValues.length;offset+=8,number++)groups.push({name:`After Splitter ${number}`,values:feederValues.slice(offset,offset+8)});
 if(includeOpm){
  const lineCodes=Object.keys(blocks).sort((a,b)=>a.localeCompare(b,undefined,{numeric:true,sensitivity:'base'}));
  for(const line of lineCodes){
   const lineBlocks=[...(blocks[line]||[])].sort((a,b)=>Number(a.sheet_number)-Number(b.sheet_number));
   for(const block of lineBlocks)groups.push({name:`OPM ${line}${String(block.sheet_number).padStart(2,'0')}`,values:(block.captions||[]).slice(0,8)});
  }
 }
 return groups;
}
function renderAtpCaptionGroups(host,groups,headingText){
 host.replaceChildren();
 const filledGroups=groups.map(group=>{
  const ports=[];
  for(let port=0;port<8;port++){
   const rawVal=String(group.values[port]||'').trim();
   if(rawVal)ports.push({port:port+1,val:rawVal});
  }
  return {name:group.name,ports};
 }).filter(g=>g.ports.length>0);
 if(!filledGroups.length){host.hidden=true;return;}
 const box=document.createElement('div');
 box.className='subpanel';
 box.style.marginTop='10px';
 box.style.background='#fcfdfb';
 const head=document.createElement('div');
 head.className='subpanel-head';
 head.style.marginBottom='8px';
 head.innerHTML=`<b>${esc(headingText)}</b><small>${filledGroups.length} blok terisi</small>`;
 const select=document.createElement('select');
 select.style.width='100%';
 select.style.padding='8px 10px';
 select.style.fontSize='11px';
 select.style.border='1px solid #d9e2d7';
 select.style.borderRadius='8px';
 select.style.background='#fff';
 filledGroups.forEach((g,idx)=>{
  const opt=document.createElement('option');
  opt.value=String(idx);
  opt.textContent=`${g.name} (${g.ports.length} port terisi)`;
  select.append(opt);
 });
 const grid=document.createElement('div');
 grid.style.display='grid';
 grid.style.gridTemplateColumns='repeat(2,minmax(0,1fr))';
 grid.style.gap='6px';
 grid.style.marginTop='8px';
 const showGroup=idx=>{
  grid.replaceChildren();
  const g=filledGroups[idx]||filledGroups[0];
  g.ports.forEach(f=>{
   const cell=document.createElement('div');
   cell.style.display='flex';
   cell.style.justifyContent='space-between';
   cell.style.alignItems='center';
   cell.style.gap='6px';
   cell.style.padding='6px 8px';
   cell.style.background='#f8faf7';
   cell.style.border='1px solid #e5ebe3';
   cell.style.borderRadius='7px';
   cell.style.fontSize='10px';
   cell.innerHTML=`<span style="color:#657467;font-weight:700">Port ${f.port}</span><span style="font-weight:600;color:#273529">${esc(f.val)}</span>`;
   grid.append(cell);
  });
 };
 select.addEventListener('change',()=>showGroup(Number(select.value)||0));
 showGroup(0);
 box.append(head,select,grid);
 host.append(box);
 host.hidden=false;
}
function renderOpmAtpSourcePreview(){
 const host=document.querySelector('#card-opm_fat [data-opm-atp-preview]');if(!host)return;
 host.hidden=true;host.replaceChildren();
}
function renderDokumenAtpSummary(){
 const host=$('dokumenAtpSummary');if(!host)return;
 const source=dokumenAtpInspection;
 if(!source){host.hidden=true;host.replaceChildren();return;}
 const feeder=source.feeder||{},distribution=source.distribution||{},blocks=distribution.blocks||{};
 const lines=Object.keys(blocks),blockCount=lines.reduce((n,code)=>n+(blocks[code]||[]).length,0);
 const emptyCount=lines.reduce((n,code)=>n+(blocks[code]||[]).filter(block=>block.empty).length,0);
 const filledBlocks=Math.max(0,blockCount-emptyCount);
 const warnings=[...(feeder.warnings||[]),...(distribution.warnings||[])];
 host.replaceChildren();
 const box=document.createElement('div');
 box.className='subpanel';
 box.style.marginTop='10px';
 box.style.background='#fcfdfb';
 box.innerHTML=`<div class="subpanel-head" style="margin-bottom:6px"><b>Ringkasan Dokumen ATP</b><small>${feeder.source_sheets?.length||0} sheet terbaca</small></div>`
  + `<div class="file-info" style="margin-top:0;color:#415043">`
  + `<div><b>After Splitter:</b> ${feeder.populated_count??0}/${feeder.count??0} posisi terisi</div>`
  + `<div><b>Before Splitter:</b> ${feeder.before_populated_count??0} nilai terdeteksi (tidak masuk caption)</div>`
  + `<div><b>OPM FAT:</b> ${filledBlocks}/${blockCount} blok terisi (${emptyCount} blok kosong)</div>`
  + (warnings.length?`<div style="margin-top:6px;color:#9a5b13">Catatan: ${esc(warnings.join(' · '))}</div>`:'')
  + `</div>`;
 host.append(box);
 const groups=buildAtpCaptionGroups(source,true,true);
 if(groups.length){
  const detailHost=document.createElement('div');
  host.append(detailHost);
  renderAtpCaptionGroups(detailHost,groups,'Rincian port terdeteksi');
 }
 host.hidden=false;
}

$('compressionMode')?.addEventListener('change',async()=>{for(const w of WORKFLOWS){const input=$(`files-${w.id}`);if(input.files.length){delete inventoryResults[w.id];delete inventoryCorrections[w.id];const saved=JSON.parse(localStorage.getItem('wg_inventory_sessions')||'{}');delete saved[w.id];localStorage.setItem('wg_inventory_sessions',JSON.stringify(saved));$(`inventory-${w.id}`).hidden=true;await prepareWorkflowFiles(w.id,[...input.files]);}}});
$('dokumenAtp').addEventListener('change',e=>{
 dokumenAtpInspection=null;renderOpmAtpSourcePreview();renderDokumenAtpSummary();$('inspectDokumenAtp').disabled=!e.target.files[0];
 $('dokumenAtpStatus').textContent=e.target.files[0]?`${e.target.files[0].name} · ${(e.target.files[0].size/1048576).toFixed(1)} MB · belum diperiksa.`:'Tanpa Dokumen ATP, caption dapat dimasukkan manual atau melalui TXT/CSV.';
});
$('inspectDokumenAtp').addEventListener('click',async()=>{
 const file=$('dokumenAtp').files[0];if(!file)return;
 const button=$('inspectDokumenAtp');button.disabled=true;button.textContent='Memeriksa…';
 try{
  const fd=new FormData();fd.append('file',file,file.name);const r=await fetch('/api/captions/dokumen-atp/inspect',{method:'POST',body:fd});const j=await r.json();if(!r.ok)throw new Error(j.detail||'Dokumen ATP gagal dibaca');dokumenAtpInspection=j;renderOpmAtpSourcePreview();renderDokumenAtpSummary();
  const feeder=j.feeder,dist=j.distribution;const lines=Object.keys(dist.blocks||{});const blockCount=lines.reduce((n,code)=>n+(dist.blocks[code]||[]).length,0);const emptyBlockCount=lines.reduce((n,code)=>n+(dist.blocks[code]||[]).filter(b=>b.empty).length,0);
  $('dokumenAtpStatus').textContent=`Sumber terbaca: ${feeder.count} posisi Feeder/Subfeeder dari ${feeder.source_sheets.length} sheet; ${blockCount} blok Distribution ditemukan (${emptyBlockCount} blok kosong); ${dist.empty_lines.length} Line seluruhnya kosong.`;
  status('Dokumen ATP berhasil diperiksa. Pilih sumber Dokumen ATP pada jenis dokumentasi yang memerlukannya.','success');
 }catch(err){dokumenAtpInspection=null;renderDokumenAtpSummary();$('dokumenAtpStatus').textContent=err.message;status(err.message,'error');}
 finally{button.disabled=false;button.textContent='Periksa sumber port';}
});
$('workbookTemplate').addEventListener('change',async e=>{
 const file=e.target.files[0];if(!file){$('templateStatus').textContent='Template bawaan akan digunakan.';return;}
 $('templateStatus').textContent='Memeriksa struktur workbook…';const fd=new FormData();fd.append('workbook',file,file.name);
 try{const r=await fetch('/api/template/inspect',{method:'POST',body:fd});const j=await r.json();if(!r.ok)throw new Error(j.detail||'Template tidak valid');const migrationNote=j.migration?.legacy_sheet_removed?` Sheet IMPLEMENTASI CLUSTER dihapus; ${j.migration.redirected_formula_references} referensi identitas dialihkan ke template.`:'';$('templateStatus').textContent=`Validasi dasar berhasil · ${j.sheets.length} sheet terdeteksi · kapasitas template ${j.template_capacity}.${migrationNote} ${j.message}`;$('templateStatus').className='file-info success';}
 catch(err){e.target.value='';$('templateStatus').textContent=err.message;$('templateStatus').className='file-info error';}
});
$('project_name').addEventListener('input',()=>{updatePreflight();saveProjectDraft();});
window.addEventListener('pagehide',saveProjectDraft);
let draftSaveTimer;['input','change'].forEach(eventName=>$('projectForm').addEventListener(eventName,e=>{if(e.target.type==='file')return;clearTimeout(draftSaveTimer);draftSaveTimer=setTimeout(saveProjectDraft,350);}));
function syncGenerateConsent(){const btn=$('generateBtn');if(!btn)return;const busy=btn.dataset.busy==='1';btn.disabled=!$('consent').checked||busy;}
const consentNotice=$('consentNotice'),consentCheckbox=$('consent');let consentNoticeRead=false;
function unlockConsentAtEnd(){if(consentNoticeRead||!consentNotice||!consentCheckbox)return;const atEnd=consentNotice.scrollTop+consentNotice.clientHeight>=consentNotice.scrollHeight-3;if(atEnd){consentNoticeRead=true;consentCheckbox.disabled=false;$('consentHint').textContent='Pemberitahuan selesai dibaca.';}}
consentNotice?.addEventListener('scroll',unlockConsentAtEnd,{passive:true});
$('consent').addEventListener('change',syncGenerateConsent);
function renderWorkflowProgress(workflows={}){
 for(const [id,item] of Object.entries(workflows)){const card=$(`workflow-progress-${id}`);if(!card)continue;card.hidden=false;const title=card.querySelector('[data-progress-title]'),pct=card.querySelector('[data-progress-percent]'),bar=card.querySelector('[data-progress-bar]'),msg=card.querySelector('[data-progress-message]');const labels={queued:'Menunggu giliran',running:item.stage_label||'Sedang diproses',completed:'Selesai',failed:'Gagal',not_used:'Tidak digunakan'};title.textContent=labels[item.status]||item.stage_label||'Sedang diproses';const value=item.status==='completed'?100:(Number.isFinite(item.percent)?Math.max(0,Math.min(99,item.percent)):null);pct.textContent=value===null?'Menunggu data progres':`${value}%`;bar.style.width=value===null?'0%':`${value}%`;bar.classList.toggle('indeterminate',item.status==='running'&&value===null);card.classList.toggle('is-failed',item.status==='failed');card.classList.toggle('is-completed',item.status==='completed');const operation=item.current_operation||item.message||item.stage_label||'';msg.textContent=item.status==='failed'?`${operation} · Tahap terakhir berhasil: ${item.last_successful_stage||'Belum ada'}`:operation;}
}

function resetWorkflowProgress(activeWorkflows=[]){
 const active=new Set(activeWorkflows);
 const states={};for(const workflow of WORKFLOWS){states[workflow.id]=active.has(workflow.id)?{status:'queued',stage_id:'queued',stage_label:'Menunggu giliran',percent:null,message:'Menunggu giliran'}:{status:'not_used',stage_id:'not_used',stage_label:'Tidak digunakan',percent:null,message:'Workflow ini tidak diproses pada Generate ini.'};}
 renderWorkflowProgress(states);
}
async function pollJobProgress(jobId,stopRef){const accessToken=sessionStorage.getItem('wg_access_token');try{const response=await fetch(`/api/jobs/${jobId}/status`,{headers:accessToken?{Authorization:`Bearer ${accessToken}`}:{},cache:'no-store'});if(response.ok){const state=await response.json();stopRef.notFoundCount=0;if(Number.isFinite(state.sequence)&&state.sequence<(stopRef.lastSequence||0))return;stopRef.lastSequence=Number.isFinite(state.sequence)?state.sequence:(stopRef.lastSequence||0);renderWorkflowProgress(state.workflows||{});if($('progressWrap')&&!$('progressWrap').hidden){const value=state.status==='completed'?100:(Number.isFinite(state.percent)?Math.min(99,state.percent):null);if(value!==null){$('progressPct').textContent=`${value}%`;$('progressBar').style.width=`${value}%`;}else{$('progressPct').textContent='—';$('progressBar').style.width='0%';}$('progressLabel').textContent=state.stage_label||'Memproses workbook';$('progressOperation').textContent=state.current_operation||state.message||'Menunggu pembaruan proses lokal.';}if(state.status==='failed')status(state.error_message||state.message||'Proses gagal.','error');if(state.status==='completed'){const art=state.artifact||{job_id:jobId,filename:'Workbook_Dokumentasi.xlsx',sha256:'',size_bytes:0,download_url:`/api/jobs/${jobId}/download`};if(!currentOutputJob||currentOutputJob.job_id!==jobId){currentOutputJob=art;try{localStorage.setItem('wg_output_job',JSON.stringify({...currentOutputJob,generatedBlob:undefined}));}catch{}}if($('outputActions'))$('outputActions').hidden=false;if($('outputArtifactInfo'))$('outputArtifactInfo').textContent=`${currentOutputJob.filename}${currentOutputJob.size_bytes?' · '+currentOutputJob.size_bytes.toLocaleString('id-ID')+' byte':''} · Siap diunduh.`;if($('outputDownloadBtn'))$('outputDownloadBtn').disabled=false;if($('generateBtn')){$('generateBtn').dataset.busy='0';syncGenerateConsent();}status('Workbook berhasil dibuat. Tombol Download sudah tersedia.','success');}if(state.status==='completed'||state.status==='failed'){stopRef.done=true;try{localStorage.removeItem('wg_active_job_id');}catch{}}}else if(response.status===410||(response.status===404&&stopRef.resume&&(stopRef.notFoundCount=(stopRef.notFoundCount||0)+1)>=30)){stopRef.done=true;try{localStorage.removeItem('wg_active_job_id');}catch{}}}catch{}}


let currentOutputJob=null;
try{const saved=JSON.parse(localStorage.getItem('wg_output_job')||'null');if(saved&&/^[a-f0-9]{32}$/.test(saved.job_id||'')&&/^[a-f0-9]{64}$/.test(saved.sha256||'')){currentOutputJob=saved;$('outputActions').hidden=false;$('outputArtifactInfo').textContent=`${saved.filename} · Tersimpan sementara di perangkat; siap diunduh.`;}}catch{}

async function outputFetch(url,options={}){
 const token=sessionStorage.getItem('wg_access_token'),headers=new Headers(options.headers||{});
 if(token)headers.set('Authorization',`Bearer ${token}`);
 return fetch(url,{...options,headers,cache:'no-store'});
}
async function downloadOutputArtifact(){
 if(!currentOutputJob)return;const button=$('outputDownloadBtn');button.disabled=true;
 try{
  const dlUrl=currentOutputJob.download_url||`/api/jobs/${currentOutputJob.job_id}/download`;
  const a=document.createElement('a');a.href=dlUrl;a.download=currentOutputJob.filename||'Workbook_Dokumentasi.xlsx';document.body.append(a);a.click();a.remove();
  status('Mengunduh workbook ke folder Download...','success');
 }catch(error){status(error.message,'error');}finally{setTimeout(()=>{button.disabled=false;},1200);}
}
$('outputDownloadBtn')?.addEventListener('click',downloadOutputArtifact);


requestAnimationFrame(unlockConsentAtEnd);syncGenerateConsent();
$('projectForm').addEventListener('submit',e=>{
 e.preventDefault();let manifest;try{if(!$('project_name').value.trim())throw new Error('Nama file output wajib diisi.');if(/[\\/:*?"<>|]/.test($('project_name').value.trim()))throw new Error('Nama file output mengandung karakter yang tidak diizinkan.');if(/\.[^.]+$/.test($('project_name').value.trim())&&!/\.xlsx$/i.test($('project_name').value.trim()))throw new Error('Gunakan ekstensi .xlsx atau tulis nama file tanpa ekstensi.');if(!$('consent').checked)throw new Error('Persetujuan pemrosesan wajib dicentang.');for(const [id,label] of [['region','Region'],['olt_name','OLT Name'],['cluster_name','Cluster Name'],['cluster_id','Cluster ID']])if(!$(id).value.trim())throw new Error(label+' wajib diisi.');manifest=buildManifest();for(const job of manifest.jobs){if(!inventoryResults[job.workflow])throw new Error(`Periksa foto untuk ${WORKFLOWS.find(w=>w.id===job.workflow)?.name||job.workflow} terlebih dahulu.`);if(inventoryResults[job.workflow].needs_review>0)throw new Error(`Lengkapi penetapan foto ${WORKFLOWS.find(w=>w.id===job.workflow)?.name||job.workflow} terlebih dahulu.`);if(hasUnsavedInventoryChanges(job.workflow))throw new Error(`Ada penetapan foto ${WORKFLOWS.find(w=>w.id===job.workflow)?.name||job.workflow} yang belum disimpan. Tekan Simpan perubahan.`);}}catch(err){status(err.message,'error');return;}
 const jobId=(crypto.randomUUID?crypto.randomUUID().replaceAll('-',''):[...crypto.getRandomValues(new Uint8Array(16))].map(x=>x.toString(16).padStart(2,'0')).join(''));manifest.job_id=jobId;try{localStorage.setItem('wg_active_job_id',jobId);}catch{}resetWorkflowProgress(manifest.jobs.map(job=>job.workflow));const fd=new FormData();fd.append('project',JSON.stringify(manifest));if($('workbookTemplate').files[0])fd.append('workbook_template',$('workbookTemplate').files[0],$('workbookTemplate').files[0].name);if($('dokumenAtp').files[0])fd.append('dokumen_atp',$('dokumenAtp').files[0],$('dokumenAtp').files[0].name);if((manifest.caption_sources.after_splitter==='dokumen_atp'||manifest.caption_sources.opm_fat==='dokumen_atp')&&!$('dokumenAtp').files[0]){status('Pilih dan periksa Dokumen ATP terlebih dahulu.','error');return;}let n=0,invalid=null;
 manifest.jobs.forEach(j=>{if(manifest.inventory_sessions?.[j.workflow])return;const input=$(`files-${j.workflow}`);const uploads=selectedFiles[j.workflow]||[...input.files].map(file=>({file,precompressed:false}));if(!uploads.length){invalid=`Pilih foto atau ZIP untuk ${WORKFLOWS.find(w=>w.id===j.workflow)?.name||j.workflow}.`;return;}for(const item of uploads){fd.append('files',item.file,`${j.workflow}__${item.file.name}`);n++;}});
 if(invalid){status(invalid,'error');return;}if(!n&&!Object.keys(manifest.inventory_sessions||{}).length){status('Tidak ada sumber foto yang dapat diproses.','error');return;}
 const btn=$('generateBtn');btn.dataset.busy='1';currentOutputJob=null;$('outputActions').hidden=true;try{localStorage.removeItem('wg_output_job');}catch{}syncGenerateConsent();$('progressWrap').hidden=false;$('progressPct').textContent='0%';$('progressBar').style.width='0%';$('progressLabel').textContent='Menyiapkan Generate';$('progressOperation').textContent='Mengirim manifest dan berkas sumber.';status('Menyiapkan berkas…');
 const xhr=new XMLHttpRequest();xhr.open('POST','/api/generate');const pollState={done:false};let pollTimer=setInterval(()=>pollJobProgress(jobId,pollState),800);const accessToken=sessionStorage.getItem('wg_access_token');if(accessToken)xhr.setRequestHeader('Authorization',`Bearer ${accessToken}`);xhr.responseType='blob';
 xhr.upload.onprogress=ev=>{if(ev.lengthComputable){const raw=Math.round(ev.loaded/ev.total*100),overall=Math.min(3,Math.round(raw*0.03));$('progressPct').textContent=`${overall}%`;$('progressBar').style.width=`${overall}%`;$('progressLabel').textContent=raw>=100?'Berkas siap · memproses workbook':'Memuat sumber';$('progressOperation').textContent=`Mengirim ${(ev.loaded/1048576).toFixed(1)} MB dari ${(ev.total/1048576).toFixed(1)} MB (${raw}%).`;if(raw>=100)status('Berkas selesai dimuat. Memproses sumber dan workbook secara lokal.');}};
 xhr.onload=()=>{
  clearInterval(pollTimer);pollJobProgress(jobId,{done:true});
  btn.dataset.busy='0';syncGenerateConsent();
  if(xhr.status>=200&&xhr.status<300){
    const jobId=xhr.getResponseHeader('X-WG-Job-ID'),sha256=xhr.getResponseHeader('X-WG-Artifact-SHA256');
    if(!/^[a-f0-9]{32}$/.test(jobId||'')||!/^[a-f0-9]{64}$/.test(sha256||'')){status('Metadata artefak hasil tidak valid.','error');return;}
    const disp=xhr.getResponseHeader('Content-Disposition')||'',utf8Match=disp.match(/filename\*\s*=\s*UTF-8''([^;]+)/i),plainMatch=disp.match(/filename\s*=\s*\"?([^\";]+)\"?/i);
    let filename='Workbook_Dokumentasi.xlsx';if(utf8Match){try{filename=decodeURIComponent(utf8Match[1]);}catch{filename=utf8Match[1];}}else if(plainMatch)filename=plainMatch[1];
    currentOutputJob={job_id:jobId,sha256,filename,size_bytes:Number(xhr.getResponseHeader('X-WG-Artifact-Size')||xhr.response?.size||0),download_url:xhr.getResponseHeader('X-WG-Download-URL')||`/api/jobs/${jobId}/download`};
    currentOutputJob.generatedBlob=xhr.response;
    try{localStorage.setItem('wg_output_job',JSON.stringify({...currentOutputJob,generatedBlob:undefined}));}catch{}
    $('outputActions').hidden=false;
    $('outputArtifactInfo').textContent=`${filename} · ${currentOutputJob.size_bytes.toLocaleString('id-ID')} byte · SHA-256 ${sha256}`;
    $('outputDownloadBtn').disabled=false;
    $('progressPct').textContent='100%';$('progressBar').style.width='100%';$('progressLabel').textContent='Selesai dan artefak tersimpan';$('progressOperation').textContent='Validasi akhir, penyimpanan artefak, dan verifikasi SHA-256 berhasil.';
    const warningHeader=xhr.getResponseHeader('X-WG-Warnings');if(warningHeader){let warnings=[];try{warnings=JSON.parse(decodeURIComponent(warningHeader));}catch{}status(`Workbook berhasil dibuat dengan peringatan: ${warnings.join(' · ')}`,'success');}
    else status('Workbook berhasil dibuat dan divalidasi. Tombol Download sudah tersedia untuk menyimpan file.','success');
    saveProjectDraft();
   }
  else{const reader=new FileReader();reader.onload=()=>{$('progressLabel').textContent='Gagal · aplikasi tidak menyelesaikan proses';let msg=`HTTP ${xhr.status}: proses gagal.`;try{const j=JSON.parse(reader.result);const d=j.detail;msg=typeof d==='string'?d:(d?.message||JSON.stringify(d||j));}catch{if(reader.result)msg=String(reader.result).slice(0,1200);}status(msg,'error');};reader.readAsText(xhr.response);}
 };
 xhr.onerror=()=>{clearInterval(pollTimer);btn.dataset.busy='0';syncGenerateConsent();$('progressLabel').textContent='Gagal · koneksi terputus';status('Koneksi terputus saat upload atau proses aplikasi. Progres tidak diselesaikan karena workbook belum diterima. Periksa koneksi dan log aplikasi.','error');};
 xhr.onloadend=()=>{};xhr.send(fd);
});
init();
(function resumeJobProgress(){let jobId='';try{jobId=localStorage.getItem('wg_active_job_id')||'';}catch{}if(!/^[a-f0-9]{32}$/.test(jobId))return;const stopRef={done:false,resume:true,notFoundCount:0};let attempts=0;const timer=setInterval(async()=>{attempts++;await pollJobProgress(jobId,stopRef);if(stopRef.done||attempts>=900){clearInterval(timer);}},1000);})();
// UI save flow: aplikasi response is authoritative; each successful save rerenders the gallery baseline.
// Legacy Pole action label retained for compatibility: "Konfirmasi grup & alokasikan foto".
// Pole FIFO allocation guidance: Foto tanpa kode grup akan dialokasikan FIFO.

$('newDocumentBtn')?.addEventListener('click',async()=>{
 const busy=$('generateBtn')?.dataset.busy==='1';
 const msg=busy?'Proses masih berjalan. Yakin ingin memulai dokumen baru?':'Bersihkan formulir dan mulai dokumen baru?';
 if(!(await atpConfirm(msg)))return;
 try{
  localStorage.removeItem('wg_active_job_id');
  localStorage.removeItem('wg_output_job');
  localStorage.removeItem('wg_project_draft');
  localStorage.removeItem('wg_inventory_sessions');
 }catch{}
 location.reload();
});


function resumeActiveJobPolling(){
 try{
  const activeId=localStorage.getItem('wg_active_job_id');
  if(activeId){
   pollJobProgress(activeId,{resume:true,lastSequence:0,notFoundCount:0,done:false});
  }
 }catch{}
}
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')resumeActiveJobPolling();});
window.addEventListener('pageshow',resumeActiveJobPolling);
