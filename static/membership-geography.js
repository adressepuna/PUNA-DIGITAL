(() => {
  const form = document.getElementById('puna-membership-form');
  const payload = document.getElementById('rdc-geo-data');
  if (!form || !payload) return;
  let geo;
  try { geo = JSON.parse(payload.textContent || '{}'); } catch (_) { return; }
  if (!Array.isArray(geo.provinces)) return;

  // Référentiel local des pays : fonctionne également lorsque le formulaire est hors ligne.
  const countrySelect = document.getElementById('residence-country');
  if (countrySelect) {
    const countryCodes = 'AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW'.split(' ');
    const names = new Intl.DisplayNames(['fr'], {type:'region'});
    const selectedCountry = countrySelect.dataset.selected || 'République démocratique du Congo';
    countryCodes.forEach(code => {
      const name = code === 'CD' ? 'République démocratique du Congo' : names.of(code);
      if (!name || [...countrySelect.options].some(option => option.value === name)) return;
      countrySelect.add(new Option(name, name, name === selectedCountry, name === selectedCountry));
    });
    if (![...countrySelect.options].some(option => option.value === selectedCountry)) {
      countrySelect.add(new Option(selectedCountry, selectedCountry, true, true));
    }
    countrySelect.value = selectedCountry;
    const rdcIds = ['rdc-province-wrap','capital-wrap','district-wrap','territory-wrap','commune-wrap'];
    const overseasRegion = document.getElementById('residence-region-wrap');
    const overseasCity = document.getElementById('residence-city-wrap');
    const regionInput = form.querySelector('[name="residence_region"]');
    const cityInput = form.querySelector('[name="residence_city"]');
    const setResidenceMode = () => {
      const isRdc = countrySelect.value === 'République démocratique du Congo';
      rdcIds.forEach(id => { const el=document.getElementById(id); if(el) el.hidden=!isRdc; });
      if (overseasRegion) overseasRegion.hidden=isRdc;
      if (overseasCity) overseasCity.hidden=isRdc;
      const province = document.getElementById('province-select');
      const district = document.getElementById('district-select');
      const territory = document.getElementById('territory-select');
      const commune = document.getElementById('commune-select');
      const capital = document.getElementById('capital-field');
      if (province) province.required=isRdc;
      if (district) district.required=isRdc && province?.value==='Kinshasa';
      if (territory) territory.required=isRdc && province?.value!=='Kinshasa';
      if (commune) commune.required=isRdc && province?.value==='Kinshasa';
      if (capital) capital.required=false;
      if (regionInput) regionInput.required=false;
      if (cityInput) cityInput.required=!isRdc;
    };
    countrySelect.addEventListener('change',setResidenceMode);
    setResidenceMode();
  }
  const fill = (select, values, label, selected='') => {
    select.replaceChildren(new Option(label, ''));
    values.forEach(value => {
      const name = typeof value === 'string' ? value : value.name;
      select.add(new Option(name, name, name === selected, name === selected));
    });
  };
  const bind = (prefix, kinshasaRequired) => {
    const province = document.getElementById(prefix + '-province-select');
    const districtWrap = document.getElementById(prefix + '-district-wrap');
    const district = document.getElementById(prefix + '-district-select');
    const territoryWrap = document.getElementById(prefix + '-territory-wrap');
    const territory = document.getElementById(prefix + '-territory-select');
    const communeWrap = document.getElementById(prefix + '-commune-wrap');
    const commune = document.getElementById(prefix + '-commune-select');
    if (!province || !district || !territory || !commune) return;
    const saved = {
      province: province.dataset.selected || '',
      district: district.dataset.selected || '',
      territory: territory.dataset.selected || '',
      commune: commune.dataset.selected || ''
    };
    const updateProvince = (restore=false) => {
      const p = geo.provinces.find(item => item.name === province.value);
      const kin = province.value === 'Kinshasa';
      districtWrap.hidden = !kin;
      territoryWrap.hidden = kin;
      communeWrap.hidden = !kin && !(territory.value);
      district.required = kin;
      territory.required = !kin;
      commune.required = kin;
      if (kin) {
        fill(district, Object.keys(geo.kinshasa?.districts || {}), 'Choisir le district', restore ? saved.district : '');
        fill(commune, geo.kinshasa?.districts?.[district.value] || [], 'Choisir la commune', restore ? saved.commune : '');
      } else {
        fill(territory, p?.territories || [], 'Choisir le territoire', restore ? saved.territory : '');
        fill(commune, [], 'Choisir une subdivision');
      }
    };
    province.addEventListener('change', () => updateProvince(false));
    district.addEventListener('change', () => {
      fill(commune, geo.kinshasa?.districts?.[district.value] || [], 'Choisir la commune');
      communeWrap.hidden = false;
    });
    territory.addEventListener('change', () => {
      const p = geo.provinces.find(item => item.name === province.value);
      const t = p?.territories.find(item => item.name === territory.value);
      fill(commune, t?.subdivisions || [], 'Choisir la subdivision', saved.commune);
      communeWrap.hidden = false;
    });
    fill(province, geo.provinces.map(p => p.name), 'Choisir une province', saved.province);
    if (saved.province) updateProvince(true);
    else updateProvince(false);
  };
  bind('origin');
  const currentLocality = form.querySelector('[name="current_locality"]');
  if (currentLocality) currentLocality.setAttribute('autocomplete','address-level3');
  const originLocality = form.querySelector('[name="origin_locality"]');
  if (originLocality) originLocality.setAttribute('autocomplete','off');
})();
