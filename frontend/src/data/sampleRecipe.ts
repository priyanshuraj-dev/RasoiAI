export interface RecipeStep {
  stepNumber: number;
  timestamp: string;
  title: string;
  spokenQuote: string;
  languageTag: string;
  instruction: string;
  visualCheckpoint: string;
  sensoryCue: string;
  stageTint: "carrot" | "turmeric" | "curry" | "terracotta";
}

export interface RecipeIngredient {
  name: string;
  measured: string;
  traditionalCue: string;
}

export interface SampleRecipe {
  title: string;
  sourceLabel: string;
  duration: string;
  servings: string;
  prepTime: string;
  cookTime: string;
  languages: string[];
  summary: string;
  ingredients: RecipeIngredient[];
  steps: RecipeStep[];
}

export const SAMPLE_RECIPE: SampleRecipe = {
  title: "Nani's Winter Gajar Ka Halwa",
  sourceLabel: "Extracted from a 6m 42s Hinglish kitchen video",
  duration: "06:42",
  servings: "4 bowls",
  prepTime: "15 mins",
  cookTime: "35 mins",
  languages: ["Hindi", "Hinglish"],
  summary:
    "Slow-simmered red winter carrots cooked in full-fat milk and ghee, finished with cardamom and roasted cashews — translated from spoken family intuition into exact steps.",
  ingredients: [
    {
      name: "Red winter carrots (Desi gajar)",
      measured: "750 g, finely grated",
      traditionalCue: '"Ek kilo se thoda kam, lal wali gajar"',
    },
    {
      name: "Full-cream milk",
      measured: "500 ml (2 cups)",
      traditionalCue: '"Do gilaas malai wala doodh"',
    },
    {
      name: "Desi ghee",
      measured: "3 tbsp",
      traditionalCue: '"Do-teen chammach bhar ke ghee"',
    },
    {
      name: "Sugar",
      measured: "90 g (approx. 1/2 cup)",
      traditionalCue: '"Meetha andaaz se, gajar meethi ho toh kam"',
    },
    {
      name: "Green cardamom (Elaichi)",
      measured: "4 pods, freshly crushed",
      traditionalCue: '"Chaar elaichi koot ke"',
    },
    {
      name: "Cashews & almonds",
      measured: "1/4 cup, roughly chopped",
      traditionalCue: '"Mutthi bhar dry fruits"',
    },
  ],
  steps: [
    {
      stepNumber: 1,
      timestamp: "00:48",
      title: "Roast the grated carrots in warm ghee",
      spokenQuote:
        '"Pehle kadhai mein ghee garam karo, phir gajar daal ke 5 minute bhuno jab tak rang khil jaye."',
      languageTag: "Hinglish",
      instruction:
        "Warm 2 tablespoons of ghee in a heavy-bottomed kadhai over medium heat. Add the grated carrots and sauté for 5–6 minutes until they soften slightly and turn bright, glossy orange.",
      visualCheckpoint: "Carrots shrink by ~20% and release gentle steam with a glossy sheen.",
      sensoryCue: "Sweet, earthy aroma replaces the raw carrot smell.",
      stageTint: "carrot",
    },
    {
      stepNumber: 2,
      timestamp: "02:14",
      title: "Simmer slowly in full-cream milk",
      spokenQuote:
        '"Ab doodh daal ke dheemi aanch pe pakne do, beech-beech mein chalate rehna."',
      languageTag: "Hindi",
      instruction:
        "Pour in 500 ml of milk and stir to combine. Bring to a gentle simmer on medium-low heat and cook uncovered for 18–20 minutes, stirring every few minutes and scraping the sides.",
      visualCheckpoint: "Milk reduces completely into moist, creamy granules clinging to the carrots.",
      sensoryCue: "Bubbles slow down to soft thick pops; no pooling milk remains at the base.",
      stageTint: "turmeric",
    },
    {
      stepNumber: 3,
      timestamp: "04:19",
      title: "Fold in sugar and let the mixture deepen",
      spokenQuote:
        '"Jab doodh sookh jaye tab cheeni daalna, pehle nahi. Phir paani chhootega aur sukhega."',
      languageTag: "Hinglish",
      instruction:
        "Add the sugar once the milk has absorbed. The halwa will briefly loosen as the sugar melts; keep stirring over medium heat for 6–7 minutes until the moisture evaporates.",
      visualCheckpoint: "Color shifts from milky orange to a rich, jammy ruby-amber.",
      sensoryCue: "Mixture pulls cleanly away from the kadhai walls when stirred.",
      stageTint: "terracotta",
    },
    {
      stepNumber: 4,
      timestamp: "05:38",
      title: "Finish with ghee-roasted nuts & crushed elaichi",
      spokenQuote:
        '"Aakhir mein ek chammach ghee, kooti elaichi aur bhune hue kaju daal ke gas band."',
      languageTag: "Hinglish",
      instruction:
        "Stir in the remaining 1 tablespoon of ghee, crushed green cardamom, and golden-toasted cashews and almonds. Cook for 2 more minutes until fragrant, then serve warm.",
      visualCheckpoint: "Thin glistening edge of ghee appears around the halwa.",
      sensoryCue: "Warm floral cardamom aroma rises immediately off the spoon.",
      stageTint: "curry",
    },
  ],
};
