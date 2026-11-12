import fs from 'node:fs/promises';
import { Presentation, PresentationFile } from 'file:///C:/Users/NITRO/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/@oai/artifact-tool/dist/artifact_tool.mjs';

const p = Presentation.create({slideSize:{width:1280,height:720}});
const navy='#142743', blue='#245bd4', teal='#078983', ink='#273955', muted='#586b80';
function text(s,txt,x,y,w,h,size,color=ink,bold=false){let t=s.shapes.add({geometry:'textbox',position:{left:x,top:y,width:w,height:h},fill:'none',line:{fill:'none',width:0}});t.text=txt;t.text.style={fontFamily:'Arial',fontSize:size,color,bold};return t;}
function title(s,txt,k){text(s,k,64,35,170,26,15,teal,true);text(s,txt,64,75,1150,68,38,navy,true);}
async function pic(s,file,x,y,w,h){const b=await fs.readFile(file); s.images.add({blob:b.buffer.slice(b.byteOffset,b.byteOffset+b.byteLength),contentType:'image/png',alt:file,fit:'contain',position:{left:x,top:y,width:w,height:h}})}
let s=p.slides.add();s.background.fill='#f5f8fd';
text(s,'INTELLIGENT PRODUCTION REPLANNING',64,48,1000,30,17,teal,true);
text(s,'Quand la production\nrencontre un imprévu',64,125,1050,128,52,navy,true);
text(s,'Comment respecter les commandes lorsque les ressources ou les délais changent ?',64,293,1020,84,29,ink);
text(s,'Pannes et retards',64,445,340,36,23,blue,true);text(s,'Contraintes de fabrication',454,445,370,36,23,blue,true);text(s,'Décision du planificateur',863,445,350,36,23,blue,true);
text(s,'Usine fictive de pièces plastiques',64,622,800,32,20,muted);
s=p.slides.add();s.background.fill='#ffffff';text(s,'Comparaison avec les solutions APS',64,48,1150,68,38,navy,true);
await pic(s,'presentation_build/image1.png',30,135,1220,575);
s=p.slides.add();s.background.fill='#ffffff';text(s,'Architecture globale de la solution',64,48,1150,68,38,navy,true);
await pic(s,'presentation_build/image2.png',30,135,1220,575);
s=p.slides.add();s.background.fill='#f3f6fb';title(s,'Architecture de déploiement cible','04  DÉPLOIEMENT');
function box(s,x,y,w,h,fill,edge='#d4dfea'){return s.shapes.add({geometry:'roundRect',position:{left:x,top:y,width:w,height:h},fill,line:{fill:edge,width:1}})}
box(s,205,173,1010,377,'#e7eef8','#c5d4e5');
text(s,'SERVEUR SÉCURISÉ  •  SERVICES CONTENEURISÉS',235,190,910,30,16,blue,true);
box(s,35,283,145,100,'#ffffff');text(s,'Utilisateur',51,300,130,34,21,navy,true);text(s,'Navigateur',51,340,130,25,16,muted);
text(s,'→',178,306,38,40,28,teal,true);
box(s,235,270,178,125,'#ffffff');text(s,'Passerelle',253,292,155,32,20,navy,true);text(s,'HTTPS + accès',253,334,150,27,16,muted);
text(s,'→',416,306,38,40,28,teal,true);
box(s,454,270,175,125,'#ffffff');text(s,'Streamlit',479,292,145,32,22,navy,true);text(s,'Interface web',479,334,150,27,16,muted);
text(s,'→',632,306,38,40,28,teal,true);
box(s,670,270,175,125,'#ffffff');text(s,'FastAPI',706,292,130,32,22,navy,true);text(s,'API + moteur',699,334,140,27,16,muted);
text(s,'→',848,306,38,40,28,teal,true);
box(s,887,270,285,125,'#ffffff');text(s,'PostgreSQL',920,292,230,32,22,navy,true);text(s,'Données et historique',918,334,235,27,16,muted);
text(s,'Stockage persistant',884,432,270,30,18,navy,true);text(s,'Sauvegardes régulières',884,468,290,30,17,muted);
text(s,'AUTHENTIFICATION',75,603,290,30,18,teal,true);text(s,'SAUVEGARDES',470,603,250,30,18,teal,true);text(s,'SUPERVISION',835,603,250,30,18,teal,true);
text(s,'Architecture proposée pour un futur déploiement.',75,660,1000,25,16,muted);
s=p.slides.add();s.background.fill=navy;
text(s,'DÉMONSTRATION',72,80,800,35,19,'#5bddcf',true);
text(s,'Place à la démonstration',72,205,1100,95,54,'#ffffff',true);
text(s,'Découvrez le parcours de notre solution.',72,322,1050,55,27,'#d6e5fb');
text(s,'Données de l’usine    /    Planning    /    Perturbation    /    Replanification',72,558,1120,50,21,'#9fd5d4');
for(let i=0;i<p.slides.items.length;i++){const img=await p.export({slide:p.slides.items[i],format:'png',scale:1});await fs.writeFile(`presentation_build/slide-${i+1}.png`,new Uint8Array(await img.arrayBuffer()));}
await (await PresentationFile.exportPptx(p)).save('presentation_output/Presentation_deploiement_professionnel.pptx');
