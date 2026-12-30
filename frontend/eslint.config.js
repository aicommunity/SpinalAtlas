// Базовые правила качества для TypeScript/React (при локальной установке eslint).
export default [
  {
    files: ['src/**/*.{ts,tsx}'],
    ignores: ['dist/**'],
    rules: {
      'no-debugger': 'error',
      'no-alert': 'warn',
      'eqeqeq': ['error', 'smart'],
      'prefer-const': 'warn',
    },
  },
];
