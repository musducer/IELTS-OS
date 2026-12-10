const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const source = fs.readFileSync(path.join(__dirname, '../src/questionCounting.ts'), 'utf8');
const moduleOut = {exports: {}};
new Function('module', 'exports', ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.CommonJS}}).outputText)(moduleOut, moduleOut.exports);
const {countAnsweredPoints, countQuestionPoints, getChoiceMultipleOutcome, getQuizQuestionLabel,
  getQuizQuestionNumber, getQuestionPointCount, getQuizScoringGroups} = moduleOut.exports;

const ordinary = (id) => ({id, type: 'CHOICE', correctAnswer: 0});
const multi = (id, keys) => ({id, type: 'CHOICE_MULTIPLE', correctAnswer: keys, options: ['A','B','C','D','E','F']});
const standard = Array.from({length: 40}, (_, index) => ordinary(`q${index + 1}`));
assert.equal(countQuestionPoints(standard), 40);
assert.equal(countAnsweredPoints(standard, {}), 0);

const last = [...Array.from({length: 37}, (_, index) => ordinary(`q${index + 1}`)), multi('q38', [1, 3, 4])];
assert.equal(last.length, 38);
assert.equal(countQuestionPoints(last), 40);
assert.equal(getQuizQuestionLabel(last, last.at(-1)), '38-40');
assert.equal(countQuestionPoints(last.slice(26)), 14); // Reading Passage 3: 27–40.

const middle = [...Array.from({length: 10}, (_, index) => ordinary(`m${index + 1}`)),
  multi('m11', [1, 3]), ordinary('m13'), multi('m14', [0, 2, 4]), ordinary('m17')];
assert.equal(getQuizQuestionLabel(middle, middle[10]), '11-12');
assert.equal(getQuizQuestionNumber(middle, 'm13'), 13);
assert.equal(getQuizQuestionLabel(middle, middle[12]), '14-16');
assert.equal(getQuizQuestionNumber(middle, 'm17'), 17);
assert.equal(countQuestionPoints(middle), 17);
assert.equal(countQuestionPoints(middle.slice(10, 12)), 3); // One passage; next passage starts at 14.
const sameBankAcrossPassages = [multi('p1last', [1]), multi('p2first', [3])];
const sectionById = new Map([['p1last', 0], ['p2first', 1]]);
assert.equal(getQuizScoringGroups(sameBankAcrossPassages, sectionById).length, 2);
assert.equal(countQuestionPoints(sameBankAcrossPassages, sectionById), 2);
assert.equal(countAnsweredPoints(sameBankAcrossPassages, {p1last: [1], p2first: [3]}, sectionById), 2);
const duplicateLegacyGroup = [multi('old1', [1]), multi('old2', [1])];
assert.equal(countQuestionPoints(duplicateLegacyGroup), getChoiceMultipleOutcome(duplicateLegacyGroup).total);
const distinctGroups = [
  {...multi('group1', [0, 1]), groupId: 'first', passageIndex: 0},
  {...multi('group2', [0, 2]), groupId: 'second', passageIndex: 0},
];
assert.equal(getQuizScoringGroups(distinctGroups).length, 2);
assert.equal(countQuestionPoints(distinctGroups), 4);
assert.equal(countAnsweredPoints(distinctGroups, {group1: [0, 1], group2: [0, 2]}), 4);
const legacyDistinct = [
  {...multi('legacy1', [0, 1]), instruction: 'Questions 1-2: Choose TWO'},
  {...multi('legacy2', [0, 2]), instruction: 'Questions 3-4: Choose TWO'},
];
assert.equal(countQuestionPoints(legacyDistinct), 4);

const q = multi('choice', [1, 3, 4]);
for (const [selected, expected] of [
  [[1,3,4],3], [[4,1,3],3], [[1,3,0],2], [[1,0,2],1], [[0,2,5],0], [[1,1,3],2], [[],0]
]) {
  const restored = JSON.parse(JSON.stringify({choice: selected}));
  assert.equal(getChoiceMultipleOutcome([q], restored).score, expected);
  assert.equal(countAnsweredPoints([q], restored), new Set(selected).size);
}
assert.equal(getChoiceMultipleOutcome([q], {choice: [0,1,2,3]}).score, 0); // Over selection.
assert.equal(getQuestionPointCount(multi('legacy', ['B','D','E'])), 3);
assert.equal(getChoiceMultipleOutcome([multi('legacy', ['B','D','E'])], {legacy: [1,3,4]}).score, 3);
const publicMulti = {id: 'public', type: 'CHOICE_MULTIPLE', scoringUnitCount: 3, options: ['A','B','C','D','E']};
const publicExam = [...Array.from({length: 37}, (_, index) => ({id: `public${index + 1}`, type: 'CHOICE'})), publicMulti];
assert.equal(getQuestionPointCount(publicMulti), 3);
assert.equal(countQuestionPoints(publicExam), 40);
assert.equal(getQuizQuestionLabel(publicExam, publicMulti), '38-40');
assert.equal(countAnsweredPoints(publicExam, {public: [1, 3]}), 2);
assert.equal(countAnsweredPoints(publicExam, {public: [1, 3, 4]}), 3);
assert.equal(getChoiceMultipleOutcome([publicMulti], {public: [1]}).total, 3);
assert.equal(getChoiceMultipleOutcome([publicMulti], {public: [1, 1, 3]}).selected.length, 2);
console.log('PASS IELTS scoring-unit count, numbering, progress and partial-credit cases');
