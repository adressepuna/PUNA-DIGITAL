(() => {
  const form=document.getElementById('puna-membership-form'),payload=document.getElementById('rdc-geo-data');
  if(!form||!payload)return;
  const $=id=>document.getElementById(id);
  let geo;try{geo=JSON.parse(payload.textContent||'{}');if(!geo.provinces?.length)throw Error();}catch(_){
    const feedback=$('membership-feedback');feedback.hidden=false;feedback.textContent='Le référentiel administratif est indisponible. Rechargez la page avant de continuer.';return;
  }
  const RDC='République démocratique du Congo',country=$('residence-country');
  const codes='AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW'.split(' ');
  let names=null;try{names=new Intl.DisplayNames(['fr'],{type:'region'});}catch(_){}
  const savedCountry=country.dataset.selected||RDC;
  const displayCountry=code=>code==='CD'?RDC:(names?.of(code)||code);
  const countries=codes.map(displayCountry).filter(x=>x&&x!==RDC).sort((a,b)=>a.localeCompare(b,'fr'));
  country.replaceChildren(new Option('Sélectionner un pays',''),new Option(RDC,RDC));
  countries.forEach(name=>country.add(new Option(name,name)));
  if(!Array.from(country.options).some(o=>o.value===savedCountry))country.add(new Option(savedCountry,savedCountry));
  country.value=savedCountry;
  const fill=(select,values,label,selected='')=>{
    select.replaceChildren(new Option(label,''));
    values.forEach(value=>{const v=typeof value==='string'?value:value.name;select.add(new Option(v,v,false,v===selected));});
    if(!values.some(v=>(typeof v==='string'?v:v.name)===selected))select.value='';
  };
  const show=(wrap,control,active,required=false)=>{
    wrap.hidden=!active;control.disabled=!active;control.required=active&&required;
  };
  function bind(origin){
    const prefix=origin?'origin-':'';
    const p=$(prefix+'province-select'),d=$(prefix+'district-select'),t=$(prefix+'territory-select'),c=$(prefix+'commune-select');
    const pw=$(origin?'origin-province-wrap':'rdc-province-wrap')||p.closest('label'),dw=$(prefix+'district-wrap'),tw=$(prefix+'territory-wrap'),cw=$(prefix+'commune-wrap');
    const capital=origin?null:$('capital-field'),capitalWrap=origin?null:$('capital-wrap');
    const saved={province:p.dataset.selected||'',district:d.dataset.selected||'',territory:t.dataset.selected||'',commune:c.dataset.selected||''};
    const state=()=>origin||country.value===RDC;
    const province=()=>geo.provinces.find(x=>x.name===p.value);
    function updateSubdivisions(restore=false){
      const kin=p.value==='Kinshasa',active=state()&&!!p.value;
      let list=[];
      if(kin&&d.value)list=geo.kinshasa?.districts?.[d.value]||[];
      if(!kin&&t.value)list=province()?.territories?.find(x=>x.name===t.value)?.subdivisions||[];
      fill(c,list,kin?'Choisir la commune':'Choisir une subdivision',restore?saved.commune:'');
      show(cw,c,active&&(kin?!!d.value:!!t.value&&!!list.length),kin);
    }
    function update(restore=false){
      const active=state(),kin=p.value==='Kinshasa',selected=!!p.value;
      show(pw,p,active,true);
      if(capital){show(capitalWrap,capital,active,false);capital.value=active?(province()?.capital||''):'';}
      show(dw,d,active&&selected&&kin,true);
      show(tw,t,active&&selected&&!kin,true);
      fill(d,kin?Object.keys(geo.kinshasa?.districts||{}):[],'Choisir le district',restore?saved.district:'');
      fill(t,!kin?province()?.territories||[]:[],'Choisir le territoire',restore?saved.territory:'');
      updateSubdivisions(restore);
    }
    fill(p,geo.provinces,'Choisir une province',saved.province);
    p.addEventListener('change',()=>update());d.addEventListener('change',()=>updateSubdivisions());t.addEventListener('change',()=>updateSubdivisions());
    update(true);
    return {update,reset(){p.value='';update();}};
  }
  const current=bind(false),origin=bind(true);
  const updateCountry=()=>{
    const abroad=country.value!==RDC;
    show($('residence-region-wrap'),form.querySelector('[name="residence_region"]'),abroad,false);
    show($('residence-city-wrap'),$('residence-city'),abroad,true);
  };
  country.addEventListener('change',()=>{current.update();updateCountry();});updateCountry();
  form.addEventListener('puna:geography-reset',()=>{country.value=RDC;current.reset();origin.reset();updateCountry();});
})();
