export const seasonView = `
<section class="view" v-if="tab===1">
  <header class="view-head"><h2>试验季</h2><p class="muted">开季、入试与关季；关季后性状记载应停写</p></header>
  <details class="help-block">
    <summary>试验季口径</summary>
    <p>开放态才允许入试与布设小区；关季后应禁止再记性状。</p>
    <p>品种作物须与试验季作物一致，否则不得入试。</p>
    <p>入试与小区计数要和田间本册、总览同源，避免只改页色。</p>
  </details>
  <div class="panel" v-if="canDispatch">
    <h3>新开试验季</h3>
    <div class="toolbar">
      <input v-model="seasonForm.code" placeholder="编号 SQ-…" />
      <input v-model="seasonForm.crop" placeholder="作物" />
      <input v-model="seasonForm.region" placeholder="区域" />
      <input v-model.number="seasonForm.year" type="number" />
      <button class="btn accent" @click="createSeason">创建</button>
    </div>
    <p class="hint">创建后默认开放入试；关季会锁住后续性状记载写口。</p>
  </div>
  <div class="panel" v-if="seasons.some(s => s.crop_conflict_count)">
    <h3 style="color:var(--danger)">作物不一致禁入试</h3>
    <p class="muted">以下试验季存在品种作物与季作物错位的入试行；服务端入试闸与小区布设闸已同拒，错位行须清退或对齐作物，页面不得亮可入试假绿。</p>
    <p v-for="s in seasons.filter(x => x.crop_conflict_count)" :key="s.id">
      <strong>{{ s.code }}</strong>（季作物 {{ s.crop }}）：
      <span class="pill bad" v-for="c in s.crop_conflicts" :key="c.entry_id">
        {{ c.variety_code }} · 品种{{ c.variety_crop }}≠季{{ c.season_crop }}
      </span>
    </p>
  </div>
  <table class="data-table stripe">
    <thead><tr><th>编号</th><th>作物</th><th>区域</th><th>年</th><th>状态</th><th>作物核验</th><th>入试</th><th>小区</th><th></th></tr></thead>
    <tbody>
      <tr v-for="s in seasons" :key="s.id">
        <td>{{ s.code }}</td><td>{{ s.crop }}</td><td>{{ s.region }}</td><td>{{ s.year }}</td>
        <td>
          <span class="pill" :class="s.status==='open'?'ok':'warn'">
            {{ s.status==='open'?'开放入试':'已关季' }}
          </span>
        </td>
        <td>
          <span class="pill ok" v-if="!s.crop_conflict_count">作物一致</span>
          <span class="pill bad" v-else :title="(s.crop_conflicts||[]).map(c => c.variety_code + ' 品种' + c.variety_crop + '≠季' + c.season_crop).join('；')">
            作物冲突 {{ s.crop_conflict_count }}
          </span>
        </td>
        <td class="num">{{ s.entry_count }}</td><td class="num">{{ s.plot_count }}</td>
        <td><button class="btn sm" v-if="canDispatch && s.status==='open'" @click="closeSeason(s.id)">关季</button></td>
      </tr>
    </tbody>
  </table>
</section>`;
