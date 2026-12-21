import test from 'node:test';
import assert from 'node:assert/strict';
import {
  allGroupNames,
  groupConnections,
  matchDefaultRule,
  parseIcon,
  registerPatternRule,
  resetPatternRules,
  resolveConnectionGroup,
  resolveIcon,
  validateGlyph,
  validateIconDataUrl,
} from '../src/lib/icons.js';

test('auto matcher detects all 6 requested providers', () => {
  const cases = [
    ['claude', 'preset:anthropic', 'Anthropic'],
    ['anthropic-work', 'preset:anthropic', 'Anthropic'],
    ['opus-4', 'preset:anthropic', 'Anthropic'],
    ['chatgpt', 'preset:openai', 'OpenAI'],
    ['codex-cli', 'preset:openai', 'OpenAI'],
    ['openai-prod', 'preset:openai', 'OpenAI'],
    ['gpt-5', 'preset:openai', 'OpenAI'],
    ['o3-mini', 'preset:openai', 'OpenAI'],
    ['aistudio-gemini', 'preset:google', 'Google'],
    ['google-vertex', 'preset:google', 'Google'],
    ['z.ai-agent', 'preset:zai', 'Z.AI'],
    ['glm-4.5', 'preset:zai', 'Z.AI'],
    ['qwen-coder', 'preset:qwen', 'Qwen'],
    ['tongyi-bot', 'preset:qwen', 'Qwen'],
    ['deepseek-r1', 'preset:deepseek', 'DeepSeek'],
    ['deep-seek-cli', 'preset:deepseek', 'DeepSeek'],
  ];
  for (const [name, expectedIcon, expectedGroup] of cases) {
    const m = matchDefaultRule('connection', name);
    assert.equal(m.icon, expectedIcon, `name=${name}`);
    assert.equal(m.group, expectedGroup, `name=${name}`);
  }
});

test('auto matcher covers identities, profiles, and generic connections', () => {
  assert.equal(resolveIcon('', 'identity', 'owner').spec.preset, 'crown');
  assert.equal(resolveIcon('', 'identity', 'ci-bot').spec.preset, 'bot');
  assert.equal(resolveIcon('', 'identity', 'alice').spec.preset, 'user');
  assert.equal(resolveIcon('', 'profile', 'claude-work').spec.preset, 'anthropic');
  assert.equal(resolveIcon('', 'profile', 'lean').spec.preset, 'zap');
  assert.equal(resolveIcon('', 'profile', 'dev-tools').spec.preset, 'code');
  assert.equal(resolveIcon('', 'connection', 'laptop').spec.preset, 'laptop');
  assert.equal(resolveIcon('', 'connection', 'routerctl-admin').spec.preset, 'shield');
  assert.equal(resolveIcon('', 'connection', 'my-term').spec.preset, 'terminal');
});

test('pluggable pattern rule overrides built-ins and unregisters cleanly', () => {
  resetPatternRules();
  const remove = registerPatternRule({
    kinds: ['connection'],
    test: /^custom-/i,
    icon: 'preset:sparkles',
    group: 'Custom Lab',
    label: 'Custom Lab',
  });
  assert.equal(resolveIcon('', 'connection', 'custom-claude').spec.preset, 'sparkles');
  assert.equal(resolveConnectionGroup({ name: 'custom-claude' }).name, 'Custom Lab');
  remove();
  assert.equal(resolveIcon('', 'connection', 'custom-claude').spec.preset, 'anthropic');
});

test('explicit icon overrides auto matcher and invalid values fall back to auto', () => {
  assert.deepEqual(resolveIcon('preset:zap', 'connection', 'claude').spec, {
    kind: 'preset',
    value: 'preset:zap',
    preset: 'zap',
  });
  assert.deepEqual(resolveIcon('glyph:⚡', 'connection', 'claude').spec, {
    kind: 'glyph',
    value: 'glyph:⚡',
    glyph: '⚡',
  });
  assert.equal(parseIcon('data:image/svg+xml;base64,PHN2Zz4=').kind, 'auto');
  assert.equal(parseIcon('https://evil.example/a.png').kind, 'auto');
  assert.ok(validateIconDataUrl('data:image/svg+xml;base64,PHN2Zz4=').length > 0);
  assert.equal(validateIconDataUrl('data:image/png;base64,iVBORw0KGgo='), '');
  assert.ok(validateGlyph('<x>').length > 0);
  assert.equal(validateGlyph('AI'), '');
});

test('groupConnections groups providers in order, respects explicit overrides and none, puts Other last', () => {
  const conns = [
    { name: 'laptop', tokens: [{ state: 'active' }] },
    { name: 'claude-work', tokens: [{ state: 'active' }, { state: 'expired' }] },
    { name: 'chatgpt', tokens: [] },
    { name: 'my-claude', group: 'none', tokens: [] },
    { name: 'local-script', group: 'Lab', tokens: [{ state: 'active' }] },
    { name: 'gemini-cli', tokens: [] },
  ];
  const groups = groupConnections(conns, { Lab: { icon: 'preset:wrench' } });
  assert.deepEqual(
    groups.map((g) => g.name),
    ['Anthropic', 'OpenAI', 'Google', 'Lab', 'Other'],
  );
  assert.equal(groups[0].activeTokens, 1);
  assert.equal(groups[0].totalTokens, 2);
  assert.equal(groups[3].explicitIcon, 'preset:wrench');
  assert.equal(groups[4].ungrouped, true);
  assert.deepEqual(
    groups[4].connections.map((c) => c.name),
    ['laptop', 'my-claude'],
  );

  const names = allGroupNames([{ connections: conns }], { Custom: {} });
  assert.ok(names.includes('Anthropic'));
  assert.ok(names.includes('Lab'));
  assert.ok(names.includes('Custom'));
  assert.ok(!names.includes('none'));
});
