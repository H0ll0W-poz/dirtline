'use strict';
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const html = fs.readFileSync(require('node:path').join(__dirname,'public','index.html'),'utf8');
const game = html.split('<script>').at(-1).split('</script>')[0];
const context = new Proxy({}, {get:(_,key) => /Gradient/.test(key) ? () => ({addColorStop(){}}) : () => {}});
const mock = () => ({querySelector:mock,querySelectorAll:()=>[],getContext:()=>context,replaceChildren(){},append(){},setAttribute(){},addEventListener(){}});
const input = JSON.parse(fs.readFileSync(0,'utf8'));
const sandbox = vm.createContext({input,assert,clearTimeout(){},setTimeout(){},
  window:{addEventListener(){}},document:{getElementById:mock,createElement:mock,querySelectorAll:()=>[],addEventListener(){}},
  requestAnimationFrame(){},localStorage:{getItem:()=>null,setItem(){}}});

const output = vm.runInContext(game + `
  player.selected=bikes.findIndex(bike=>bikeId(bike)===input.bike);
  assert.ok(player.selected>=0);
  restart();
  if (input.state) run=input.state;
  for (const [mask,count] of input.inputs) {
    for(let i=0;i<count;i++) advanceRace(raceConfig.step,bikes[player.selected],!!(mask&1),Number(!!(mask&2))-Number(!!(mask&4)));
  }
  if (input.close) { finishLift(); run.combo=emptyCombo(); }
  JSON.stringify(run);
`,sandbox,{timeout:3500});
process.stdout.write(output);
