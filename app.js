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
let loadedWorkbook=null;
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
  if(!/\.xlsx$/i.test(f.name)){alert("احفظ الملف بصيغة XLSX ثم ارفعه مجدداً.");excelInput.value="";return;}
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
    loadedWorkbook=wb;
    workbookSheetNames=wb.SheetNames.filter(n=>{const sh=wb.Sheets[n];return !!(sh&&sh["!ref"]&&XLSX.utils.decode_range(sh["!ref"]).e.r>=8);});
    renderImagePreviews();
    wb.SheetNames.forEach(n=>{
      const chip=document.createElement("span");
      chip.className="sheet-chip";
      chip.textContent="▦ "+n;
      sheetList.append(chip);
    });
    workbookPanel.classList.remove("hidden");
    statusEl.textContent="تمت قراءة "+workbookSheetNames.length+" صفحات مواد من ملف Excel بنجاح.";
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
    // Always expose the OCR response diagnostics, even when the server returns
    // only a detected grid and omits cell_map / rowwise metadata.
    const diag=document.createElement("details");
    diag.className="source-image-details";
    const diagSummary=document.createElement("summary");
    diagSummary.textContent="تشخيص قراءة OCR لكل صف وحالة الخادم";
    diag.append(diagSummary);
    const diagStatus=document.createElement("p");
    diagStatus.textContent="المحرك: "+(result.engine||"غير محدد")+
      " — قراءة صفوف مستقلة: "+(result.rowwise===true?"نعم":result.rowwise===false?"لا":"غير موضح")+
      " — cell_map: "+(result.cell_map?"وصل":"غير موجود")+
      " — تقارير الصفوف: "+(Array.isArray(result.row_reports)?result.row_reports.length:"غير موجودة")+
      " — عدد الكلمات: "+(result.word_count??"غير متاح")+
      " — عدد الأسطر: "+(result.line_count??"غير متاح")+
      " — حالة OCR: "+(result.ocrspace_status||result.status||"غير متاحة")+
      (result.fallback_reason?" — سبب التحويل إلى القراءة المحلية: "+result.fallback_reason:"");
    diag.append(diagStatus);
    if(Array.isArray(result.row_reports)&&result.row_reports.length){
      result.row_reports.forEach(report=>{
        const item=document.createElement("p");
        const preview=report.parsed_text_preview?(" — النص: "+report.parsed_text_preview):" — لم تُرجع الخدمة نصاً";
        const error=report.error?(" — "+report.error):"";
        item.textContent="الصف "+(Number(report.row_index)+1)+": كلمات الإحداثيات "+(report.word_count??0)+
          "، كلمات OCR "+(report.overlay_word_count??0)+
          "، طول النص "+(report.parsed_text_length??0)+preview+error;
        diag.append(item);
      });
    }else{
      const missing=document.createElement("p");
      missing.textContent="لم تصل تقارير القراءة المستقلة لكل صف من الخادم. ظهور خطوط الجدول وحدها يعني أن تقسيم الجدول وصل، لكنه لا يثبت أن OCR لكل صف قد نُفّذ.";
      diag.append(missing);
    }
    card.append(diag);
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


// ---------- Fixed-row Excel review and safe export ----------
function sheetStudentRecords(sheet){
  const range=XLSX.utils.decode_range(sheet["!ref"]||"A1:A1");
  const out=[];
  for(let r=8;r<=range.e.r;r++){
    const surname=sheet[XLSX.utils.encode_cell({r,c:1})]?.v;
    const first=sheet[XLSX.utils.encode_cell({r,c:2})]?.v;
    if(surname==null||first==null)continue;
    out.push({row:r+1,full:(String(surname)+" "+String(first)).trim()});
  }
  return out;
}
function isTotalHeading(value){
  return /المجموع(?:\s*(?:العام|الكلي|النهائي))?|\btotal\b|\bsum\b/i.test(String(value??"").replace(/\s+/g," ").trim());
}
function subjectTotalColumn(sheet){
  const range=XLSX.utils.decode_range(sheet["!ref"]||"A1:A1");
  for(let c=4;c<=range.e.c;c++){
    const heading=sheet[XLSX.utils.encode_cell({r:7,c})]?.v;
    if(isTotalHeading(heading))return c;
  }
  return null;
}
function subjectMarkColumns(sheet){
  const range=XLSX.utils.decode_range(sheet["!ref"]||"A1:A1");
  const cols=[];
  for(let c=4;c<=range.e.c;c++){
    const h=sheet[XLSX.utils.encode_cell({r:7,c})]?.v;
    const code=sheet[XLSX.utils.encode_cell({r:6,c})]?.v;
    if(h==null)continue;
    const text=String(h);
    if(/ملاحظ|obs/i.test(text)||isTotalHeading(text))continue;
    if(/\/\s*10|\/\s*20/.test(text) || (code!=null && /^\d+$/.test(String(code))))cols.push(c);
  }
  return cols;
}
function arabicDigits(value){
  return String(value??"")
    .replace(/[٠-٩]/g,d=>String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
    .replace(/[٫،]/g,".")
    .replace(/[٬]/g,"")
    .trim();
}
function parseCellMark(value){
  // Keep numeric values above 20 so the separate total column is not discarded.
  let text=arabicDigits(value).replace(/\s+/g,"");
  if(!text)return null;
  text=text.replace(/^[=:؛;]+|[=:؛;]+$/g,"");
  if(!/^[+-]?\d+(?:\.\d+)?$/.test(text))return null;
  const number=Number(text);
  return Number.isFinite(number)&&number>=0&&number<=9999?String(number):null;
}
function imageTotalColumnIndex(rows){
  const header=rows?.[0];
  if(!header)return null;
  const match=(header.cells||[]).find(cell=>isTotalHeading(cell.text));
  return match?Number(match.column_index):null;
}
function extractRowValues(row,totalColumnIndex,expectedMarkCount){
  const cells=[...(row.cells||[])].sort((a,b)=>a.column_index-b.column_index);
  let resolvedTotalColumn=totalColumnIndex;
  // If OCR missed the printed "المجموع" heading, a single extra value above
  // 20 is a safe total candidate only when the row has exactly one extra number.
  if(resolvedTotalColumn==null&&Number.isInteger(expectedMarkCount)){
    const numeric=cells.map(c=>({cell:c,value:parseCellMark(c.text)})).filter(x=>x.value!==null);
    const oversized=numeric.filter(x=>Number(x.value)>20);
    if(numeric.length===expectedMarkCount+1&&oversized.length===1){
      resolvedTotalColumn=Number(oversized[0].cell.column_index);
    }
  }
  const totalCell=resolvedTotalColumn==null?null:cells.find(c=>Number(c.column_index)===resolvedTotalColumn);
  const total=parseCellMark(totalCell?.text);
  const names=cells.map(c=>String(c.text||"").trim())
    .filter(t=>t&&!/^\d{4}[-/]\d{1,2}[-/]\d{1,2}$/.test(t)&&!/^[\d٠-٩.,٫٬\s]+$/.test(t));
  const marks=cells.filter(c=>resolvedTotalColumn==null||Number(c.column_index)!==resolvedTotalColumn)
    .map(c=>parseCellMark(c.text)).filter(v=>v!==null).reverse();
  return {nameText:names.join(" ").trim(),marks,total,inferredTotal:totalColumnIndex==null&&resolvedTotalColumn!=null};
}
function buildExcelReview(data){
  const host=document.getElementById("excelReview");
  if(!host||!loadedWorkbook)return;
  host.replaceChildren();
  const heading=document.createElement("h3");heading.textContent="مراجعة العلامات حسب ترتيب الصفوف";
  const intro=document.createElement("p");
  intro.textContent="لا نطابق أسماء التلاميذ آلياً. الصف الأول بعد عنوان الجدول يقابل أول تلميذ في Excel، والثاني يقابل الثاني، وهكذا. تأكد أن ترتيب التلاميذ في الصورة هو نفسه في ورقة المادة.";
  const overwriteLabel=document.createElement("label");overwriteLabel.className="overwrite-option";
  const overwrite=document.createElement("input");overwrite.type="checkbox";overwrite.id="allowOverwrite";
  overwriteLabel.append(overwrite,document.createTextNode(" أسمح باستبدال العلامات الموجودة مسبقاً (اتركه غير محدد للحفاظ عليها)"));
  const tableWrap=document.createElement("div");tableWrap.className="cell-map-scroll";
  const table=document.createElement("table");table.className="cell-map-table review-table";
  const head=document.createElement("tr");
  ["المادة","صف الصورة","صف Excel / التلميذ","العلامات المقروءة","المجموع","الحالة"].forEach(t=>{const th=document.createElement("th");th.textContent=t;head.append(th);});
  table.append(head);
  const jobs=[];
  let alignmentErrors=[];
  (data.results||[]).forEach((result)=>{
    const sheet=loadedWorkbook.Sheets[result.subject];
    if(!sheet)return;
    const students=sheetStudentRecords(sheet), markCols=subjectMarkColumns(sheet);
    const excelTotalCol=subjectTotalColumn(sheet);
    const allRows=result.cell_map?.rows||[];
    const photoTotalCol=imageTotalColumnIndex(allRows);
    // Row 1 is the table header. Keep every following physical row in place:
    // an empty/failed OCR row must never cause later marks to shift upward.
    const pupilRows=allRows.slice(1);
    if(pupilRows.length!==students.length){
      alignmentErrors.push(result.subject+": الصورة فيها "+pupilRows.length+" صفوف بعد العنوان، وExcel فيه "+students.length+" تلميذاً.");
    }
    pupilRows.forEach((row,rowOffset)=>{
      const extracted=extractRowValues(row,photoTotalCol,markCols.length);
      const student=students[rowOffset]||null;
      const tr=document.createElement("tr");
      const subjectTd=document.createElement("td");subjectTd.textContent=result.subject;tr.append(subjectTd);
      const photoRowTd=document.createElement("td");photoRowTd.textContent=String(rowOffset+1);tr.append(photoRowTd);
      const pupilTd=document.createElement("td");
      pupilTd.textContent=student?("صف "+student.row+" — "+student.full):"لا يوجد صف مقابل في Excel";
      tr.append(pupilTd);
      const marksTd=document.createElement("td");marksTd.className="review-marks";
      const markInputs=[];
      for(let i=0;i<markCols.length;i++){
        const input=document.createElement("input");input.type="text";input.inputMode="decimal";input.placeholder="—";input.className="review-mark";
        input.value=extracted.marks[i]??"";input.setAttribute("aria-label","العلامة "+(i+1));
        marksTd.append(input);markInputs.push(input);
      }
      if(extracted.marks.length!==markCols.length){
        const mismatch=document.createElement("small");mismatch.className="review-warning";
        mismatch.textContent="تم استخراج "+extracted.marks.length+" من أصل "+markCols.length+" علامات؛ راجع الخانات يدوياً.";
        marksTd.append(mismatch);
      }
      tr.append(marksTd);
      const totalTd=document.createElement("td");totalTd.className="review-total";
      const totalInput=document.createElement("input");totalInput.type="text";totalInput.inputMode="decimal";totalInput.placeholder="المجموع";totalInput.className="review-mark review-total-input";
      totalInput.value=extracted.total??"";totalInput.setAttribute("aria-label","المجموع");
      totalTd.append(totalInput);
      if(photoTotalCol==null&&extracted.total==null){
        const totalHint=document.createElement("small");totalHint.className="review-warning";totalHint.textContent="لم يُتعرف على عنوان المجموع في الصورة";
        totalTd.append(totalHint);
      }
      if(excelTotalCol==null){
        const excelTotalHint=document.createElement("small");excelTotalHint.className="review-warning";excelTotalHint.textContent="لا يوجد عمود مجموع محدد في Excel";
        totalTd.append(excelTotalHint);
      }
      tr.append(totalTd);
      const status=document.createElement("td");status.className="review-status";
      status.textContent=student?(extracted.marks.length===markCols.length?"مرتبط بموضع الصف — راجع العلامات":"صف ثابت؛ توجد خانات تحتاج إلى مراجعة"):"لا يمكن التصدير قبل تصحيح عدد الصفوف.";
      if(!student||extracted.marks.length!==markCols.length)status.classList.add("review-warning");
      table.append(tr);
      jobs.push({subject:result.subject,rowNumber:student?.row||null,markInputs,totalInput,hasTotalColumn:excelTotalCol!=null,expectedMarks:markCols.length});
    });
  });
  tableWrap.append(table);
  const alignmentMsg=document.createElement("p");alignmentMsg.className="status";
  if(alignmentErrors.length){
    alignmentMsg.classList.add("review-warning");
    alignmentMsg.textContent="توقف آمن: "+alignmentErrors.join(" ");
  }else{
    alignmentMsg.textContent="عدد الصفوف متطابق مع قائمة Excel. لن نستخدم الأسماء للتعرّف أو نقل العلامات.";
  }
  const exportBtn=document.createElement("button");exportBtn.type="button";exportBtn.className="primary-btn";exportBtn.textContent="إنشاء نسخة Excel بعد المراجعة";
  const resultMsg=document.createElement("p");resultMsg.className="status";
  exportBtn.disabled=alignmentErrors.length>0;
  exportBtn.addEventListener("click",async()=>{
    if(alignmentErrors.length){resultMsg.textContent="لا يمكن التصدير: صحّح اختلاف عدد الصفوف أولاً.";return;}
    const updates=[];
    for(const job of jobs){
      if(!job.rowNumber){resultMsg.textContent="تعذر تحديد صف مطابق في Excel. لم يتم إدراج أي علامة.";return;}
      if(job.markInputs.length!==job.expectedMarks){resultMsg.textContent="تعذر تحديد أعمدة العلامات. لم يتم إدراج أي علامة.";return;}
      const marks=job.markInputs.map(i=>{
        const value=i.value.trim();
        if(!value)return null;
        if(!/^\d+(?:\.\d+)?$/.test(value)||Number(value)>20)return NaN;
        return Number(value);
      });
      if(marks.some(v=>Number.isNaN(v))){resultMsg.textContent="راجع العلامات: أدخل أرقاماً من 0 إلى 20 أو اترك الخانة فارغة.";return;}
      const totalText=job.totalInput?.value.trim()??"";
      let total=null;
      if(totalText){
        if(!/^\d+(?:\.\d+)?$/.test(totalText)||Number(totalText)>9999){resultMsg.textContent="تحقق من قيمة المجموع: أدخل عدداً من 0 إلى 9999.";return;}
        if(job.hasTotalColumn)total=Number(totalText);
      }
      if(marks.some(v=>v!==null)||total!==null)updates.push({subject:job.subject,row_number:job.rowNumber,marks,total});
    }
    if(!updates.length){resultMsg.textContent="لا توجد علامات لإدراجها. أدخل العلامات أو صحّح القراءة أولاً.";return;}
    exportBtn.disabled=true;exportBtn.textContent="جارٍ إنشاء نسخة Excel…";
    try{
      const form=new FormData();form.append("workbook",excelFile,excelFile.name);
      form.append("updates",JSON.stringify(updates));form.append("overwrite",String(overwrite.checked));
      const response=await fetch(OCR_API_URL.replace(/\/$/,"")+"/api/fill-workbook",{method:"POST",body:form});
      if(!response.ok){const err=await response.json().catch(()=>({}));throw new Error(err.detail||"تعذر إنشاء ملف Excel.");}
      const blob=await response.blob();const url=URL.createObjectURL(blob);
      const a=document.createElement("a");a.href=url;
      a.download=excelFile.name.replace(/\.(xlsx|xls)$/i,"")+"_7ajz-filled.xlsx";
      document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),3000);
      resultMsg.textContent="تم إنشاء نسخة جديدة حسب مواضع الصفوف. الملف الأصلي لم يتغير.";
    }catch(e){resultMsg.textContent=e.message||"حدث خطأ أثناء إنشاء الملف.";}
    finally{exportBtn.disabled=false;exportBtn.textContent="إنشاء نسخة Excel بعد المراجعة";}
  });
  host.append(heading,intro,overwriteLabel,tableWrap,alignmentMsg,exportBtn,resultMsg);
  host.classList.remove("hidden");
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
    buildExcelReview(data);
    statusEl.textContent="اكتملت القراءة. راجع مواضع الصفوف والعلامات ثم أنشئ نسخة Excel جديدة."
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
