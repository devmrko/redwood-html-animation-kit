export function defaultPresentationAiProvider(caps) {
    if (caps.cli.available && caps.cli.tools.includes('codex'))
        return 'cli';
    if (caps.openai.available)
        return 'openai';
    if (caps.oci.available && caps.oci.model && caps.oci.compartment && (caps.oci.region || caps.oci.regions[caps.oci.profile]))
        return 'oci';
    if (caps.cli.available)
        return 'cli';
    return caps.oci.available ? 'oci' : 'openai';
}
export function createPresentationAiConnection(doc, options) {
    const root = doc.createElement('details');
    root.className = 'rf-ai-connection';
    const summary = doc.createElement('summary');
    summary.textContent = 'AI 연결';
    root.append(summary);
    const makeInput = (label, entries) => { const field = doc.createElement('label'); field.append(label); const input = entries ? doc.createElement('select') : doc.createElement('input'); for (const [value, text] of entries ?? []) {
        const option = doc.createElement('option');
        option.value = value;
        option.textContent = text;
        input.append(option);
    } field.append(input); return { field, input }; };
    const provider = makeInput('연결 방식', [['openai', 'OpenAI 호환 API'], ['oci', 'OCI CLI'], ['cli', '설치된 Codex·Claude']]), model = makeInput('모델 (비우면 기본값)'), tool = makeInput('프로그램', []), profile = makeInput('OCI 프로파일', []), region = makeInput('OCI 리전'), compartment = makeInput('컴파트먼트 이름 또는 OCID'), format = makeInput('OCI 모델 API', [['GENERIC', 'Generic'], ['COHERE', 'Cohere']]);
    const oci = doc.createElement('div');
    oci.className = 'rf-ai-oci';
    oci.append(profile.field, region.field, compartment.field, format.field);
    root.append(provider.field, tool.field, oci, model.field);
    const reset = doc.createElement('button');
    reset.type = 'button';
    reset.className = 'rf-button';
    reset.textContent = '기본 연결로 변경';
    reset.disabled = true;
    root.append(reset);
    const status = doc.createElement('p');
    status.className = 'rf-ai-connection-status';
    root.append(status);
    status.textContent = 'AI 연결 확인 중…';
    const controls = [provider, model, tool, profile, region, compartment, format];
    let capabilities, busy = false;
    const key = 'presentation-ai-connection-v1';
    const modelPicker = makeInput('모델', []), modelRefresh = doc.createElement('button'), modelStatus = doc.createElement('p');
    modelRefresh.type = 'button';
    modelRefresh.className = 'rf-button';
    modelRefresh.textContent = '목록 새로고침';
    modelStatus.className = 'rf-ai-connection-status';
    modelStatus.setAttribute('role', 'status');
    const modelCatalog = doc.createElement('div');
    modelCatalog.className = 'rf-ai-model-catalog';
    modelCatalog.append(modelPicker.field, modelRefresh, modelStatus);
    root.insertBefore(modelCatalog, model.field);
    let catalogTool = '', catalog, loading = false, epoch = 0, manual = false;
    function paintModels() {
        const enabled = provider.input.value === 'cli' && Boolean(options.loadModels);
        modelCatalog.hidden = !enabled;
        if (!enabled) {
            model.field.hidden = false;
            return;
        }
        const entries = [['', '기본 모델'], ...(catalog?.models ?? []).map(m => [m.id, `${m.label}${m.label === m.id ? '' : ` · ${m.id}`}`]), ['__custom__', '직접 입력…']];
        modelPicker.input.replaceChildren();
        for (const [id, label] of entries) {
            const option = doc.createElement('option');
            option.value = id;
            option.textContent = label;
            modelPicker.input.append(option);
        }
        const known = Boolean(model.input.value && catalog?.models.some(m => m.id === model.input.value));
        modelPicker.input.value = manual || Boolean(model.input.value && !known) ? '__custom__' : model.input.value;
        model.field.hidden = modelPicker.input.value !== '__custom__';
        modelPicker.input.disabled = busy || !capabilities;
        modelRefresh.disabled = busy || loading || !capabilities;
    }
    async function refreshModels() {
        if (busy || provider.input.value !== 'cli' || !options.loadModels)
            return;
        const selected = tool.input.value, request = ++epoch;
        catalogTool = selected;
        catalog = undefined;
        loading = true;
        modelStatus.textContent = '모델 목록 조회 중…';
        paintModels();
        try {
            const result = await options.loadModels(selected);
            if (request !== epoch || provider.input.value !== 'cli' || tool.input.value !== selected)
                return;
            if (result.tool !== selected || !Array.isArray(result.models))
                throw Error('모델 목록 응답을 확인해 주세요.');
            catalog = result;
            modelStatus.textContent = result.models.length ? `CLI 제공 모델 ${result.models.length}개 · 실제 사용 권한은 요청 시 확인됩니다.` : 'CLI가 모델 목록을 반환하지 않았습니다. 직접 입력할 수 있습니다.';
        }
        catch (error) {
            if (request === epoch) {
                modelStatus.textContent = error instanceof Error ? error.message : '모델 목록을 조회하지 못했습니다. 직접 입력할 수 있습니다.';
            }
        }
        finally {
            if (request === epoch) {
                loading = false;
                paintModels();
            }
        }
    }
    function syncModels() { if (provider.input.value !== 'cli') {
        ++epoch;
        loading = false;
        catalogTool = '';
        catalog = undefined;
    } paintModels(); if (capabilities && options.loadModels && provider.input.value === 'cli' && catalogTool !== tool.input.value)
        void refreshModels(); }
    modelRefresh.onclick = () => { void refreshModels(); };
    modelPicker.input.addEventListener('change', () => { manual = modelPicker.input.value === '__custom__'; if (!manual) {
        model.input.value = modelPicker.input.value;
        changed();
    } paintModels(); if (manual)
        model.input.focus(); });
    function value() { return { provider: provider.input.value, model: model.input.value, tool: tool.input.value, profile: profile.input.value, region: region.input.value, compartment: compartment.input.value, apiFormat: format.input.value }; }
    function description() { const choice = value(); return choice.provider === 'openai' ? choice.model || capabilities?.openai.model || 'OpenAI 호환 API' : choice.provider === 'cli' ? `${choice.tool || 'CLI'} · ${choice.model || '기본 모델'}` : `OCI · ${choice.region || '리전 미설정'} · ${choice.model || '모델 미설정'}`; }
    function changed() { try {
        options.storage?.setItem(key, JSON.stringify(value()));
    }
    catch { } options.onChange?.(value()); }
    function appearance(reset = false) { const which = provider.input.value; oci.hidden = which !== 'oci'; tool.field.hidden = which !== 'cli'; if (reset) {
        manual = false;
        model.input.value = which === 'openai' ? capabilities?.openai.model ?? '' : which === 'oci' ? capabilities?.oci.model ?? '' : '';
    } status.textContent = capabilities?.[which]?.available ? which === 'openai' ? '서버의 .env 설정 사용' : which === 'oci' ? '프로파일 감지됨 · 리전·모델·컴파트먼트 확인' : '설치 감지됨 · 기존 CLI 로그인 사용' : '설정이 없습니다. .env 또는 CLI 설치·로그인을 확인하세요.'; }
    function setValue(choice) { const switched = (choice.provider && choice.provider !== provider.input.value) || (choice.tool && choice.tool !== tool.input.value); if (choice.provider && ['openai', 'oci', 'cli'].includes(choice.provider))
        provider.input.value = choice.provider; appearance(Boolean(switched && !Object.hasOwn(choice, 'model'))); for (const [key, field] of Object.entries({ model, tool, profile, region, compartment, apiFormat: format }))
        if (typeof choice[key] === 'string')
            field.input.value = choice[key]; manual = false; changed(); syncModels(); }
    function setDisabled(disabled) { busy = disabled; reset.disabled = disabled || !capabilities; controls.forEach(c => c.input.disabled = disabled || !capabilities); if (disabled)
        paintModels();
    else
        syncModels(); }
    reset.onclick = () => { if (!capabilities || busy)
        return; const selected = defaultPresentationAiProvider(capabilities); setValue({ provider: selected, tool: capabilities.cli.tools.includes('codex') ? 'codex' : capabilities.cli.tools[0] ?? '', model: selected === 'openai' ? capabilities.openai.model : selected === 'oci' ? capabilities.oci.model : '' }); };
    provider.input.addEventListener('change', () => { appearance(true); changed(); syncModels(); });
    tool.input.addEventListener('change', () => { model.input.value = ''; manual = false; changed(); syncModels(); });
    profile.input.addEventListener('change', () => { region.input.value = capabilities?.oci.regions[profile.input.value] || capabilities?.oci.region || ''; changed(); });
    controls.filter(c => c !== provider && c !== profile && c !== tool).forEach(c => c.input.addEventListener('change', () => { changed(); paintModels(); }));
    setDisabled(false);
    appearance();
    const ready = options.loadCapabilities().then(caps => {
        capabilities = caps;
        for (const [control, entries] of [[tool, caps.cli.tools], [profile, caps.oci.profiles]]) {
            for (const name of entries) {
                const option = doc.createElement('option');
                option.value = option.textContent = name;
                control.input.append(option);
            }
        }
        provider.input.value = defaultPresentationAiProvider(caps);
        if (caps.cli.tools.includes('codex'))
            tool.input.value = 'codex';
        profile.input.value = caps.oci.profile;
        region.input.value = caps.oci.region || caps.oci.regions[profile.input.value] || '';
        compartment.input.value = caps.oci.compartment;
        format.input.value = caps.oci.apiFormat || 'GENERIC';
        appearance(true);
        let stored = {};
        try {
            stored = JSON.parse(options.storage?.getItem(key) || '{}');
        }
        catch { }
        const initial = { ...stored, ...options.initial };
        if (options.initial?.provider && options.initial.provider !== stored.provider && !options.initial.model)
            initial.model = options.initial.provider === 'openai' ? caps.openai.model : options.initial.provider === 'oci' ? caps.oci.model : '';
        if (options.initial?.tool && options.initial.tool !== stored.tool && !options.initial.model)
            initial.model = '';
        setValue(initial);
        setDisabled(busy);
        return caps;
    }).catch(error => { status.textContent = String(error?.message || error); throw error; });
    return { root, ready, value, description, setValue, setDisabled };
}
