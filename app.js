const excelInput=document.getElementById("excelFile");
const imagesInput=document.getElementById("imagesFile");
const excelInfo=document.getElementById("excelInfo");
const imagesInfo=document.getElementById("imagesInfo");
const preview=document.getElementById("imagePreview");
const analyzeBtn=document.getElementById("analyzeBtn");
const statusEl=document.getElementById("status");
const workbookPanel=document.getElementById("workbookPanel");
const sheetList=document.getElementById("sheetList");
const ocrPanel=document.getElementById("ocrPanel");
const ocrResults=document.getElementById("ocrResults");
let latestOcrData=null;
let workbookSheetNames=[];
let imageSubjects=[];

// Set this only after deploying the backend. Never put secret API keys here.
const OCR_API_URL="https://sevenajz-ocr.onrender.com";
let excelFile=null;
let imageFiles=[];
const MAX_EXCEL=10*1024*1024;
const MAX_IMAGE=5*1024*1024;
const MAX_IMAGES=10;
const fmt=n=>n<1048576?(n/1024).toFixed(0)+" KB":(n/1048576).toFixed(1)+" MB";

function updateButton(){
  const assigned=imageFiles.length>0 && imageSubjects.length===imageFiles.length && imageSubjects.every(Boolean);
  analyzeBtn.disabled=!(excelFile&&imageFiles.length&&assigned);
  if(excelFile&&imageFiles.length&&!assigned)statusEl.textContent="اختر مادة لكل صورة قبل بدء القراءة.";
  else if(excelFile&&imageFiles.length)statusEl.textContent="الملفات جاهزة. تم تحديد مادة لكل صورة.";
}

function renderImagePreviews(){
  preview.replaceChildren();
  imageFiles.forEach((f,i)=>{
    const item=document.createElement("div");
    const img=document.createElement("img");
    const tag=document.createElement("span");
    const subjectLabel=document.createElement("label");
    const subjectSelect=document.createElement("select");
    item.className="preview-item";
    img.src=URL.createObjectURL(f);
    img.alt="صورة كشف "+(i+1);
    tag.textContent=i+1;
    subjectLabel.className="photo-subject-label";
    subjectLabel.textContent="مادة هذه الصورة";
    subjectSelect.className="photo-subject-select";
    subjectSelect.setAttribute("aria-label","مادة الصورة "+(i+1));
    const placeholder=document.createElement("option");
    placeholder.value="";
    placeholder.textContent=workbookSheetNames.length?"اختر المادة":"ارفع Excel أولاً";
    subjectSelect.append(placeholder);
    workbookSheetNames.forEach(name=>{
      const option=document.createElement("option");
      option.value=name;
      option.textContent=name;
      subjectSelect.append(option);
    });
    subjectSelect.value=imageSubjects[i]||"";
    subjectSelect.disabled=!workbookSheetNames.length;
    subjectSelect.addEventListener("change",()=>{
      imageSubjects[i]=subjectSelect.value;
      updateButton();
    });
    item.append(img,tag,subjectLabel,subjectSelect);
    preview.append(item);
  });
}

excelInput.addEventListener("change",async()=>{
  const f=excelInput.files&&excelInput.files[0];
  if(!f)return;
  if(f.size>MAX_EXCEL){alert("حجم ملف Excel يتجاوز 10 MB.");excelInput.value="";return;}
  if(!/\.(xlsx|xls)$/i.test(f.name)){alert("اختر ملف XLS أو XLSX.");return;}
  excelFile=f;
  excelInfo.classList.remove("hidden");
  excelInfo.textContent="✓ "+f.name+" — "+fmt(f.size);
  await inspectWorkbook(f);
  updateButton();
});

imagesInput.addEventListener("change",()=>{
  const chosen=Array.from(imagesInput.files||[]);
  if(chosen.length>MAX_IMAGES){alert("يمكن اختيار 10 صور كحد أقصى.");imagesInput.value="";return;}
  const invalid=chosen.find(f=>f.size>MAX_IMAGE);
  if(invalid){alert("الصورة "+invalid.name+" أكبر من 5 MB.");imagesInput.value="";return;}
  if(chosen.some(f=>!f.type.startsWith("image/"))){alert("توجد ملفات ليست صوراً.");return;}
  imageFiles=chosen;
  imageSubjects=chosen.map(()=> "");
  imagesInfo.classList.toggle("hidden",!chosen.length);
  imagesInfo.textContent=chosen.length+" صور محددة — "+fmt(chosen.reduce((s,f)=>s+f.size,0));
  renderImagePreviews();
  updateButton();
});

async function inspectWorkbook(file){
  workbookPanel.classList.add("hidden");
  sheetList.replaceChildren();
  if(!window.XLSX){statusEl.textContent="تعذر تحميل مكتبة Excel. تحقق من اتصال الإنترنت ثم أعد المحاولة.";return;}
  try{
    const data=new Uint8Array(await file.arrayBuffer());
    const wb=XLSX.read(data,{type:"array"});
    workbookSheetNames=wb.SheetNames.slice();
    renderImagePreviews();
    wb.SheetNames.forEach(n=>{
      const chip=document.createElement("span");
      chip.className="sheet-chip";
      chip.textContent="▦ "+n;
      sheetList.append(chip);
    });
    workbookPanel.classList.remove("hidden");
    statusEl.textContent="تمت قراءة "+wb.SheetNames.length+" صفحات من ملف Excel بنجاح.";
  }catch(e){
    console.error(e);
    statusEl.textContent="لم نتمكن من قراءة هذا الملف. جرّب حفظه بصيغة XLSX ثم ارفعه مجدداً.";
  }
}

function downloadOcrResult(){
  if(!latestOcrData)return;
  const blob=new Blob([JSON.stringify(latestOcrData,null,2)],{type:"application/json;charset=utf-8"});
  const url=URL.createObjectURL(blob);
  const a=document.createElement("a");
  a.href=url;
  a.download="7ajz-ocr-result.json";
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function showOcrResults(data){
  latestOcrData=data;
  ocrResults.replaceChildren();
  const download=document.createElement("button");
  download.type="button";
  download.className="download-ocr-btn";
  download.textContent="تنزيل نتيجة OCR";
  download.addEventListener("click",downloadOcrResult);
  ocrResults.append(download);
  (data.results||[]).forEach((result,index)=>{
    const card=document.createElement("article");
    card.className="ocr-image-result";
    const heading=document.createElement("strong");
    heading.textContent=result.image||("الصورة "+(index+1));
    card.append(heading);
    const sourceFile=imageFiles[index];
    if(sourceFile && result.grid){
      const grid=result.grid;
      const gridInfo=document.createElement("p");
      gridInfo.className="grid-detection-info";
      const rowCount=Math.max(0,(grid.horizontal_lines||[]).length-1);
      const colCount=Math.max(0,(grid.vertical_lines||[]).length-1);
      gridInfo.textContent=grid.error||("تقسيم مبدئي: "+rowCount+" صفوف × "+colCount+" أعمدة — راجع الخطوط فوق الصورة");
      card.append(gridInfo);
      if((grid.horizontal_lines||[]).length || (grid.vertical_lines||[]).length){
        const stage=document.createElement("div");
        stage.className="detected-grid-stage";
        const image=document.createElement("img");
        image.src=URL.createObjectURL(sourceFile);
        image.alt="الصورة مع خطوط تقسيم الجدول";
        const overlay=document.createElementNS("http://www.w3.org/2000/svg","svg");
        overlay.setAttribute("viewBox","0 0 1000 1000");
        overlay.setAttribute("preserveAspectRatio","none");
        overlay.setAttribute("aria-hidden","true");
        (grid.horizontal_lines||[]).forEach(ratio=>{
          const line=document.createElementNS("http://www.w3.org/2000/svg","line");
          line.setAttribute("x1","0");line.setAttribute("x2","1000");
          line.setAttribute("y1",String(ratio*1000));line.setAttribute("y2",String(ratio*1000));
          line.setAttribute("class","grid-horizontal");
          overlay.append(line);
        });
        (grid.vertical_lines||[]).forEach(ratio=>{
          const line=document.createElementNS("http://www.w3.org/2000/svg","line");
          line.setAttribute("x1",String(ratio*1000));line.setAttribute("x2",String(ratio*1000));
          line.setAttribute("y1","0");line.setAttribute("y2","1000");
          line.setAttribute("class","grid-vertical");
          overlay.append(line);
        });
        stage.append(image,overlay);
        card.append(stage);
      }
    }
    const cellMap=result.cell_map;
    if(cellMap){
      const cellTitle=document.createElement("h4");
      cellTitle.textContent="النصوص موزعة حسب خلايا الجدول — "+(result.subject||"المادة");
      card.append(cellTitle);
      const cellInfo=document.createElement("p");
      cellInfo.className="grid-detection-info";
      cellInfo.textContent=result.rowwise?("وضع الاختبار: قراءة مستقلة لكل صف مع تثبيت حدود الأعمدة الأصلية. عدد الصفوف: "+cellMap.row_count+"، عدد الأعمدة: "+cellMap.column_count+". الخلايا الفارغة أو الصفوف المتعثرة تحتاج إلى مراجعة يدوية."): (cellMap.error||("تم تقسيم الجدول مبدئياً إلى "+cellMap.row_count+" صفوف و"+cellMap.column_count+" أعمدة."));
      card.append(cellInfo);
      if(cellMap.rows&&cellMap.rows.length){
        const wrap=document.createElement("div");
        wrap.className="cell-map-scroll";
        const table=document.createElement("table");
        table.className="cell-map-table";
        cellMap.rows.forEach((row,rowIndex)=>{
          const tr=document.createElement("tr");
          // OCR table cells are commonly returned left-to-right. Reverse them
          // for the Arabic sheet preview so the rightmost column appears first
          // (student names), matching the photographed table.
          [...(row.cells||[])].reverse().forEach((cell)=>{
            const td=document.createElement("td");
            const value=document.createElement("span");
            value.textContent=cell.text||"—";
            const score=document.createElement("small");
            score.textContent=cell.text?(cell.confidence==null?"":Math.round(cell.confidence*100)+"٪"):"";
            td.append(value,score);
            tr.append(td);
          });
          // Keep the row index at the far left, not before the names column.
          const rowHead=document.createElement("th");
          rowHead.scope="row";
          rowHead.textContent=(row.status==="needs_review"?"⚠ ":"")+String(rowIndex+1);
          if(row.status==="needs_review")rowHead.title="هذا الصف يحتاج إلى مراجعة يدوية";
          tr.append(rowHead);
          table.append(tr);
        });
        wrap.append(table);
        card.append(wrap);
      }
    }
    if(sourceFile){
      const details=document.createElement("details");
      details.className="source-image-details";
      const summary=document.createElement("summary");
      summary.textContent="عرض الصورة الأصلية";
      const original=document.createElement("img");
      original.className="source-image-full";
      original.src=URL.createObjectURL(sourceFile);
      original.alt="الصورة الأصلية رقم "+(index+1);
      details.append(summary,original);
      card.append(details);
    }
    const sparseTitle=document.createElement("h4");
    sparseTitle.textContent="القراءة المحسّنة للنصوص المتفرقة";
    card.append(sparseTitle);
    const sparseLines=result.sparse_lines||[];
    if(sparseLines.length){
      sparseLines.forEach(line=>{
        const row=document.createElement("p");
        const value=document.createElement("span");
        const confidence=document.createElement("small");
        value.textContent=line.text;
        confidence.textContent=line.confidence==null?"لم تُقدّر الثقة":("ثقة OCR: "+Math.round(line.confidence*100)+"٪");
        row.append(value,confidence);
        card.append(row);
      });
    }else{
      const empty=document.createElement("p");
      empty.textContent="لم تنتج المحاولة المحسّنة نصوصاً إضافية.";
      card.append(empty);
    }
    const originalTitle=document.createElement("details");
    const originalSummary=document.createElement("summary");
    originalSummary.textContent="عرض نتيجة القراءة القديمة (الصفحة كاملة)";
    originalTitle.append(originalSummary);
    (result.lines||[]).forEach(line=>{
      const row=document.createElement("p");
      const value=document.createElement("span");
      const confidence=document.createElement("small");
      value.textContent=line.text;
      confidence.textContent=line.confidence==null?"لم تُقدّر الثقة":("ثقة OCR: "+Math.round(line.confidence*100)+"٪");
      row.append(value,confidence);
      originalTitle.append(row);
    });
    card.append(originalTitle);
    ocrResults.append(card);
  });
  ocrPanel.classList.remove("hidden");
}

analyzeBtn.addEventListener("click",async()=>{
  if(!excelFile||!imageFiles.length)return;
  if(!OCR_API_URL){
    statusEl.textContent="ملفاتك جاهزة، لكن خادم OCR لم يُنشر بعد. لن نرسل صورك إلى أي خدمة خارجية الآن.";
    return;
  }
  analyzeBtn.disabled=true;
  analyzeBtn.textContent="جارٍ قراءة الصور…";
  statusEl.textContent="يتم تقسيم كل صورة إلى صفوف مستقلة، ثم قراءة كل صف مع الحفاظ على حدود الأعمدة وترتيب الخلايا. قد تستغرق العملية وقتاً أطول.";
  ocrPanel.classList.add("hidden");
  try{
    const form=new FormData();
    imageFiles.forEach((file,index)=>{form.append("files",file,file.name);form.append("subjects",imageSubjects[index]);});
    const response=await fetch(OCR_API_URL.replace(/\/$/,"")+"/api/ocr",{method:"POST",body:form});
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(data.detail||"تعذر إكمال قراءة الصور.");
    showOcrResults(data);
    statusEl.textContent="اكتملت القراءة وتحديد خطوط الجدول مبدئياً. راجع التقسيم؛ لم تُنقل أي علامة إلى ملف Excel."
  }catch(error){
    statusEl.textContent=error.message||"تعذر الاتصال بخادم OCR. حاول لاحقاً.";
  }finally{
    analyzeBtn.disabled=!(excelFile&&imageFiles.length&&imageSubjects.length===imageFiles.length&&imageSubjects.every(Boolean));
    analyzeBtn.textContent="✦ بدء قراءة الصور ←";
  }
});

if("serviceWorker"in navigator){
  window.addEventListener("load",()=>navigator.serviceWorker.register("./sw.js").catch(()=>{}));
}


const testDiagnosticBtn=document.getElementById("testDiagnosticBtn");
const testDiagnosticResults=document.getElementById("testDiagnosticResults");

function renderTestDiagnostic(data){
  testDiagnosticResults.replaceChildren();
  (data.results||[]).forEach((item)=>{
    const card=document.createElement("article");
    card.className="diagnostic-card";
    const title=document.createElement("strong");
    title.textContent=item.name;
    card.append(title);
    if(item.error){
      const error=document.createElement("p");
      error.className="diagnostic-error";
      error.textContent="تعذر الفحص: "+item.error;
      card.append(error);
      testDiagnosticResults.append(card);
      return;
    }
    const meta=document.createElement("p");
    meta.className="diagnostic-meta";
    meta.textContent="الأبعاد: "+item.width+" × "+item.height+" — خطوط أفقية محتملة: "+item.horizontal_lines.length+" — خطوط عمودية محتملة: "+item.vertical_lines.length;
    const stage=document.createElement("div");
    stage.className="diagnostic-image-stage";
    const image=document.createElement("img");
    image.src=item.image_url;
    image.alt=item.name;
    image.loading="lazy";
    const overlay=document.createElementNS("http://www.w3.org/2000/svg","svg");
    overlay.setAttribute("viewBox","0 0 1000 1000");
    overlay.setAttribute("preserveAspectRatio","none");
    overlay.setAttribute("aria-hidden","true");
    item.horizontal_lines.forEach((ratio)=>{
      const line=document.createElementNS("http://www.w3.org/2000/svg","line");
      line.setAttribute("x1","0");line.setAttribute("x2","1000");
      line.setAttribute("y1",String(ratio*1000));line.setAttribute("y2",String(ratio*1000));
      line.setAttribute("class","detected-horizontal");
      overlay.append(line);
    });
    item.vertical_lines.forEach((ratio)=>{
      const line=document.createElementNS("http://www.w3.org/2000/svg","line");
      line.setAttribute("x1",String(ratio*1000));line.setAttribute("x2",String(ratio*1000));
      line.setAttribute("y1","0");line.setAttribute("y2","1000");
      line.setAttribute("class","detected-vertical");
      overlay.append(line);
    });
    stage.append(image,overlay);
    const link=document.createElement("a");
    link.href=item.image_url;
    link.target="_blank";
    link.rel="noopener";
    link.textContent="فتح الصورة الأصلية";
    card.append(meta,stage,link);
    testDiagnosticResults.append(card);
  });
}

if(testDiagnosticBtn){
  testDiagnosticBtn.addEventListener("click",async()=>{
    testDiagnosticBtn.disabled=true;
    testDiagnosticBtn.textContent="جارٍ فحص الصورتين…";
    testDiagnosticResults.replaceChildren();
    try{
      const response=await fetch(OCR_API_URL.replace(/\/$/,"")+"/api/diagnose-tests");
      const data=await response.json().catch(()=>({}));
      if(!response.ok)throw new Error(data.detail||"تعذر تشغيل الفحص.");
      renderTestDiagnostic(data);
      testDiagnosticResults.classList.remove("hidden");
      statusEl.textContent="اكتمل الفحص الأولي. الخطوط الملونة تقديرات آلية وليست حدود خلايا مؤكدة.";
    }catch(error){
      statusEl.textContent=error.message||"تعذر الاتصال بخادم الفحص.";
    }finally{
      testDiagnosticBtn.disabled=false;
      testDiagnosticBtn.textContent="فحص صور الاختبار الموجودة في GitHub";
    }
  });
}
