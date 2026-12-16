(() => {
  const form = document.getElementById('puna-membership-form');
  const payload = document.getElementById('rdc-geo-data');
  if (!form || !payload) return;
  let geo;
  try { geo = JSON.parse(payload.textContent || '{}'); } catch (_) { return; }
  if (!Array.isArray(geo.provinces)) return;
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
