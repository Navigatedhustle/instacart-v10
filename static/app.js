\
/* Minimal interactivity */
function copyAllInstacartQueries() {
  const area = document.getElementById('allQueries');
  if (!area) return;
  area.select();
  document.execCommand('copy');
  const btn = document.getElementById('copyAllBtn');
  if (btn) { btn.textContent = 'Copied!'; setTimeout(()=>btn.textContent='Copy All Searches', 1500); }
}

function exportPlanJSON() {
  const data = document.getElementById('plan-json').textContent;
  const blob = new Blob([data], {type: 'application/json'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'plan.json';
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

async function importPlanJSON(input) {
  const file = input.files[0];
  if (!file) return;
  const text = await file.text();
  try {
    const plan = JSON.parse(text);
    localStorage.setItem('lastPlan', JSON.stringify(plan));
    alert('Plan imported. Refreshing...');
    location.reload();
  } catch(e) {
    alert('Invalid JSON');
  }
}

function exportGroceryCSV() {
  const table = document.getElementById('grocery-csv-data');
  if (!table) return;
  const rows = JSON.parse(table.textContent);
  const header = ["Item","Aisle","Qty","Unit","Est Price","Protein/Serving","Cals/Serving"];
  const csvRows = [header.join(",")];
  rows.forEach(r => {
    csvRows.push([r.name, r.aisle, r.qty, r.unit, r.price, r.protein, r.cals].map(x => `"${String(x).replaceAll('"','""')}"`).join(","));
  });
  const blob = new Blob([csvRows.join("\n")], {type: 'text/csv'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'grocery_list.csv';
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function toggleCollapse(id) {
  const el = document.getElementById(id);
  if (el) el.classList.toggle('hidden');
}

function swapItem(dayIndex, mealIndex) {
  const altId = `alts-${dayIndex}-${mealIndex}`;
  toggleCollapse(altId);
}

function printSection(id) {
  const node = document.getElementById(id);
  if (!node) return;
  const w = window.open('', 'PRINT', 'height=800,width=1000');
  w.document.write('<html><head><title>' + document.title  + '</title>');
  w.document.write('<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/tailwindcss@2.2.19/dist/tailwind.min.css">');
  w.document.write('<style>body{background:white;color:black} .card{box-shadow:none;border:1px solid #eee}</style>');
  w.document.write('</head><body>');
  w.document.write(node.innerHTML);
  w.document.write('</body></html>');
  w.document.close();
  w.focus();
  w.print();
  w.close();
  return true;
}
